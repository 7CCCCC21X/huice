"""Fixed, post-only quotes on newly listed 15-minute markets. Disabled by default; switched and sized on the control page
(PREOPEN_15M and the PREOPEN_* settings are Config's: LiveBot.preopen_apply starts, stops or restarts this mode as they change).

The model trader does not choose these orders: their identity, clock and fixed
size are checked independently. Records live in a separate, synchronous SQLite
ledger; unknown submissions are looked up by their saved hash, never re-signed.

Review fixes (the second revision): a definite refusal (post-only crossing, a
4xx) ends the order instead of leaving it "unknown" with its money reserved for
good; cancels and reads of a pair that has not reached its end are tried again
with a growing wait, not every half second; a pair whose orders are confirmed
gone with nothing filled gives its reservation back at once, and the queue takes
the soonest window first, only PREOPEN_AHEAD_MINUTES ahead; the size, the price
and the cards are settings; the listing's fields can be probed read-only before
the mode is switched on; the rate-limit cooldown is shared with the bot's own
API client; a crash of this mode no longer stops the bot.

1.126.0: every listed window is quoted — PREOPEN_AHEAD_MINUTES defaults to 1440
(a day) and any day counts — and the discovery stays cheap at that width: each
card's windows are asked in start order, the first unlisted one every poll (the
one Predict lists next), up to MISS_STOP unlisted in a row once a minute. Open
orders on the account that nobody here placed no longer hold the mode (their
money counts in the balance check). The rate limiter's cooldown is a hold, and a
pair whose first request it refused leaves no record: a later poll places it.

1.127.0: the quotes survive a restart and a settings change — an active pair
that is what the settings say (size, price, signed expiry, card) is taken over,
its queue position kept; one that is not is withdrawn and the window quoted
again under a new salt (attempt). A window withdrawn before its start by a stop,
a pause or an external cancel is quoted again too, at most MAX_ATTEMPTS times
(never after Predict's own refusal). The process stopping leaves the orders on
the book: the signed expiry is the backstop, the next process takes them over.
1.127.1: the request wrapper takes a cancel's answer (no "data" key) as the
success it is; only an explicit success=false is a refusal.

Audit PRE-LATE-FILL: an order off the book is ended by a read of its record made
LATE_FILL_MS after it left, not by the one right after its removal, which may
not show the last seconds' matches yet — a pair withdrawn with nothing filled
gives its reservation back a minute on, not at once (Controller.ended).
"""
from __future__ import annotations

import asyncio
import collections
import contextlib
import copy
import dataclasses
import datetime as dt
import functools
import hashlib
import itertools
import json
import logging
import math
import operator
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal as D
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Iterator, Mapping, NamedTuple

import main as core

LOG = logging.getLogger(__name__)
TERMINAL = {"removed", "not_sent", "rejected", "not_found", "final"}  # states an order cannot leave: nothing is left to cancel
NEVER_PLACED = {"not_sent", "rejected", "not_found"}                  # ...of which these never tied money up
RETRY_MS, RETRY_MAX_MS = 15_000, 120_000  # a closing pair's cancels and reads are tried again this long after a try, doubling to the cap
GIVE_UP_MS = 15 * 60_000  # after a window's start + this, an order Predict cannot show by its hash is taken as never placed (it expired before the start)
LATE_FILL_MS = 60_000     # an order off the book is ended only by a read of its record made this long after it left: an earlier one may not show its last matches yet (Controller.ended)
FILLS_SEEN_MAX = 16       # an order's fill increments kept with the moment each was seen (fills_seen, 1.154.82): past this many, the last one takes the rest
SPRINT_MS = 2_000         # the last stretch (past the cancel time, before the expiry): an order still open is asked to be cancelled this often, no backoff
REFRESH_MS = 30_000       # an active window's market is read again this often (matching on; a status change withdraws the pair)
REFRESH_FAR_MS = 900_000  # ...a window starting more than an hour away: this often (a day's windows must not cost a read a second; 1.134.1: 15 min, was 5)
ACCOUNT_PAGE_S = 1.5      # the account snapshot's pace: this long per page of open orders (1,140 orders = 23 pages every 35 s, not every 5), the poll at least
REFRESH_BATCH = 8         # refresh_active: at most this many market reads an iteration, three at a time (a burst of due windows is spread)
REFRESH_FAR_SHARE = 2     # ...this many of them kept for the windows more than an hour from their start, the rest going to the nearer ones first (1.155.41)
# 1.154.21 — the rule taker's own key (RULE_API_KEY) borrowed while that taker is idle (Controller.lender). 11-17: this mode's key ran
# at its pace all day (220 a minute: a new window's orders 13 s behind its listing, the account snapshot 481 s a read), the rule
# taker's key idle but for its hours (01:00–07:00 Beijing) and the makers' moments
LEND_BEFORE_MS = 5 * 60_000   # that key is the rule taker's alone from this long before it next needs it at speed (rules.RuleTaker.busy_in)
LEND_PAGE_S = 0.5             # ...and a snapshot read is begun on it only with this long a page (and LEND_BEFORE_MS) to spare before then
LEND_SNAPSHOT_LEAVE = 2.0     # ...its pages leaving this many tokens more than the placements and reads borrowed there (PredictApi.leave): those go first
LEND_YIELD_MIN_S = 20.0       # ...but for half the read's own pace at the most (this at least): then beside them, so a backlog borrowing on and on never keeps it from finishing
LEND_OFF_S = 600.0            # after that key refused a request (a 429, a 401 / 403) nothing more goes out on it for this long
# 1.154.48 — that key is no longer this mode's alone to borrow: the model trader's reads go there when the bot's key keeps them
# waiting (1.154.45) and the orderbook feed's wait there (1.154.47), both ahead of this mode's. 11-25 20:49: 原策略借用 134 次、
# 盘口借用 71 次、预挂借用 1 次 of the key's 220 a minute — and the account snapshot, begun there because the key was "idle",
# got its 246 pages at a few a minute behind them: 暂不新挂：账户快照过期（1205 秒前读到）, every new listing held
LEND_SNAPSHOT_OTHERS = 0.25   # a snapshot is begun on that key only while the others' requests there in the last minute are under this share of its pace
LEND_SNAPSHOT_MIN_S = 40.0    # ...and one begun there is given up once it has taken half the snapshot's own pace (ACCOUNT_PAGE_S a page; this at
#                               least): read on this mode's own key instead — where its pages go ahead of the mode's other reads (snap_api) —
#                               and no snapshot on that key for LEND_OFF_S
LEND_WARM_S = 60.0            # the sign-in on that key is kept fresh this often while it may be borrowed
FIRST_WARM_S = 60.0           # ...and the fresh listings' client's (first_keep_warm, 1.154.33), the mode's other clients' (own_keep_warm, 1.155.47)
GIVE_WAY_MAX_S = 20.0     # 1.154.23: what waits for the rule taker's seconds (Controller.yielding) waits no longer than this
HOLD_RETRY_MS = 5_000     # a held candidate (hold(): a stale snapshot, the cooldown, the pause; or the budget) waits this long on the side, then is placed again — never read again meanwhile
FRESH_FIRST_MS = 10 ** 13  # 1.154.8: a window found at its listing is queued this far ahead of any start — placed before the backlog (queue_rank)
# 1.154.94 (the owner picked it after /preopen 排队, 12-02 10:00: four cards listed together, seven levels each — BNB 5-minute's first
# level rested 0.3 s after it was found, BTC 15-minute's 2.0 s, BTC 5-minute's 1.6 s): a listing's deeper levels wait this long on the
# side before they are queued, the first levels of every card listed with them going out alone meanwhile — on the fresh listings'
# client, its token bucket and the workers. Nobody stood at the deeper prices as they were placed (同价位中位 0 份), and nobody's
# queue position there is lost by a few seconds
FRESH_DEEP_WAIT_MS = 3_000
FIRST_SNAPSHOT_GRACE_MS = 300_000  # 1.154.8: after a start, the status re-reads and the known windows' re-reads wait for the first account snapshot
#                                    (every placement does) — this long at most, so a snapshot failing for good stops neither
ERROR_RETRY_MS = 30_000   # ...and one whose placement raised (a read failed, the market's tokens could not be told) this long
WRITE_PROBE_KEY = "write_probe"  # 1.155.43: the ledger's own value written to see whether the file takes a write again (Ledger.writable)
WRITE_RETRY_MS, WRITE_RETRY_MAX_MS = 500, 10_000  # 1.155.43: a ledger that could not be written is tried again this long on (the loop's next turn), doubling to the cap (Controller.write_again)
WRITE_BUSY_MS = 50  # 1.155.43: ...and how long a write waits for another program's lock on the file before it is refused (sqlite3's own 5 seconds each stood the whole bot still, its withdrawals with it: 10 and 15 seconds on end measured). 1.155.46 (the tenth outside review, P1-005): the first one too — it still waited those 5 seconds, and a withdrawal at its cancel time went out behind it, 5.0 s late
# 1.155.49 — a commit puts its pages in the ledger's log (WAL) and is done; the one that takes the log past this many pages also folds it into the
# file, and waits for the disk to have it: up to 1.3 s of the event loop in one save on the volume the bot runs on (/diag, 12-24 14:09; it takes
# 3,000 writes a second), at SQLite's own thousand. A tenth as many, ten times as often — on a stand-in for that disk the longest save 1.35 s -> 0.15 s,
# all of them together 6% more; 1,500 saves all over the file, a page each: the longest 0.30 s -> 0.04 s, together 0.46 s -> 0.80 s. Not in a
# thread: a second connection that folds while this one writes can damage the file (SQLite's WAL-reset bug, every version before 3.51.3)
LOG_FOLD_PAGES = 100
LOCK_WAIT_MS = 5_000  # ...and how long such a lock goes on before it is told (Controller.wrote): what that one write waited out in silence before
HALT_MS = 180_000         # a stock card's exchange quote whose own time stands still this long in session: trading halted (a VI, a 临停)
STALE_HOLD = "（行情超过 1 分钟没更新，先不恢复）"  # 1.155.30: a hold kept while the stock's feed is quiet in session (card_hold)
CARD_CHECK_MS = 5_000     # the stock cards' limit / halt check (card_hold) this often
CARD_HOLD_NEAR_MS = 60 * 60_000  # ...and a hold keeps back / withdraws only the windows starting within this (a day's windows stay: the hold is about the next ones)
LUNCH = {"sh": (dt.time(11, 30), dt.time(13, 0)), "hk": (dt.time(12, 0), dt.time(13, 0))}  # the lunch breaks (Beijing time) the halt rule does not count (core.quiet_ms)
FILL_SETTLE_MS = 45 * 60_000  # a pair with a fill is cleared by the result: "stuck" only this long past the start
# 1.154.81 (the owner: 改): a filled pair whose market Predict has not called settled yet (settle_pair: settle_wait — 1.154.77 waits
# for that word) is shown as waiting on Predict, a problem only this long past its window's end; the hourly and daily markets were
# called stuck half an hour on, while Predict was still to write 已结算
SETTLE_WAIT_MAX_MS = 6 * 3600_000
REFUSALS_KEPT = 1000  # 1.154.81: the refusals checked against the balance (refusal_context) kept for the status, since the start
# 1.154.90 (the owner: "预挂怎么看比如挂最新的场次 前面有多少人提前挂好了 / 目前会不会一出就立马挂上 / 观察下新的市场是多久更新一次"): a
# window found at its listing and placed (a fresh record) keeps the moments around its listing — the last probe that found it not
# listed yet (miss_ms: it was listed after that probe went out), the read that found it (seen_ms), both sides answered (placed_ms),
# Predict's own createdAt (listed_ms) — and its book is read once right after (look_queue): what stood ahead of each level, by
# side (queue_figures). /preopen 排队 says it all (queue_text); the records export has it a column each
QUEUE_LOOKS_KEPT = 400  # the windows whose book read is remembered (one read a window), the finished ones let go past this many
QUEUE_REPORT = 20       # /preopen 排队: the latest this many fresh windows counted
QUEUE_SHOWN = 8         # ...and this many of them a line each
LISTING_MISS_KEPT = 64  # the probes that found a window not listed yet, kept by window until it is (miss_ms)
FRESH_GAP_MS = 60_000   # ...and a window found listed no later than this after such a probe is one placed at its listing (fresh): one found
#                         after a restart, or after a pause of the discovery, was listed some time before — what stood ahead of it then is
#                         not what the question is about, nor is how soon it was found
# 1.154.93 (the owner picked a read-only test of it): Predict's createdAt came 54 s before the category answered a new 5- or 15-minute
# window (9 minutes for an hourly one) — /preopen 排队, 12-01. Is the market readable — and on sale, and bid on by others — by its id
# before that? While a card's next window is awaited (awaiting, entered the range at most SNIFF_WINDOW_MS ago), the ids above the
# highest known are read (sniff_round); a market found is kept (sniffed) with its book as then, and a fresh record of it carries that
# The answer (1.155.32, 12-17): no. Read by its id a new market is REGISTERED / CANCEL_ONLY, not visible, its book empty (519
# of the 522 fresh windows read so, 12-01–12-10); it turns OPEN and visible in the very moment its category answers (one
# followed every 2 s, 12-17 08:15 UTC: OPEN at 08:19:31.7, the category at 08:19:32.2, 4,779 shares bid at 49¢ by 08:19:34.1).
# Nothing can be placed on it earlier — the race is the first second after it opens. Kept: what /preopen 排队 says of it
WRITES_KEEP_MS = 10_000  # 1.154.97: the most orders taken in a minute written to the ledger at most this often while it climbs (note_speed)
SNIFF_S = 1.0            # a round this often (when it found nothing)
SNIFF_SPAN = 3           # ...reading this many ids above the highest known, side by side
SNIFF_BURST = 60         # ...and the ids after those found at once, up to this many a round (a catch-up after a start)
SNIFF_WINDOW_MS = 15 * 60_000  # an awaited window entered the range this long ago at the most (a card never listed is not sniffed for)
SNIFF_KEPT = 500         # markets read by id kept, the oldest let go
SNIFF_REST_S = 600.0     # a read answered otherwise than with the market or a 404: no more rounds for this long
SNIFF_FRESH_MS = 300_000  # a market read by id has its book read too when created this recently (or of no stated age): not a catch-up's
# 1.154.82 (an outside audit, 11-28) — refusal_line's verdict on its table (refusal_table): 基本可以确定 only with REFUSAL_MIN refusals, the
# refusal rate of the levels placed past the balance REFUSAL_RATIO times the others' or more, and so many levels under the balance that
# at the past-the-balance rate REFUSAL_EXPECT of them would have been refused; 看不出来 once REFUSAL_PLACED_MIN levels are out with
# fewer than REFUSAL_ONE_SIDE of them on one side of the balance
REFUSAL_MIN = 10
REFUSAL_RATIO = 3.0
REFUSAL_EXPECT = 5.0
REFUSAL_PLACED_MIN = 20
REFUSAL_ONE_SIDE = 0.05
SKIP_RETRY_MS = 60_000    # a listed window that is no candidate (a missing field, a fee, a status) is asked again this often, not every poll
SKIPPED_UNREAD = "已发布的场次读不到（404）"
SKIPPED_MARKET = ("状态 ", "交易状态 ", "挂单费率 ", "缺少 id", "问题里的时间段")  # 1.155.51: ...the reasons its market gives (candidate_problem's words): such a window does not wait to be hung (unplaced)
MONITOR_MS = 5_000        # an active pair's orders are looked at this often (monitor_pair), the first look 10 s after the placement
# an order is not sent with less than this left to its expiry (1.155.13: Predict's two minutes and a second over them — HTTP 400 "expiry
# is too soon (minimum 2 minutes from now)", rules.py 1.154.52 — where a minute was: one sent with 60–120 s left was refused, one of its
# level's attempts spent. The entry cut-off keeps a window back well before this, core.PREOPEN_MIN_LIFE_S: entry_cutoff)
SEND_MIN_LEFT_MS = 121_000
DUPLICATE_WORDS = ("already exist", "already placed", "duplicate", "exists")  # Predict has the order: not a refusal
REFUSED_STATUSES = {"REJECTED", "INVALIDATED", "FAILED"}  # an order's record ending so with nothing filled: Predict's deferred refusal
WITHDRAWN_STATUSES = {"CANCELLED", "CANCELED"}  # ...or withdrawn (1.155.51: one of a round still resting, and not by this bot — note_taken_off)
PREDICT_OWN_REASONS = {"", "USER", "ONCHAIN"}  # 1.155.41: a new-protocol order's statusReason when the account itself took it off (or none given): no refusal (monitor_pair)
# 1.154.65 — a level Predict refused is quoted again this long after the refusal, while its window starts this far ahead or more (and
# within MAX_ATTEMPTS: a refusal counts as one). It never was: "the same order would be refused again" — but the commonest refusal,
# a post-only bid that would cross, is a book's state, and books move (11-26, another deployment: 645 levels "不再报价" after a
# backlog was placed soonest first, the examples all starting within minutes). A refused order fills nothing: the cost is requests
REFUSED_RETRY_MS = 10 * 60_000
REFUSED_RETRY_AHEAD_MS = 30 * 60_000
# 1.154.83 (the owner, of BTC 5-minute and 15-minute windows with levels missing: "好多没挂上") — PREOPEN_BALANCE_CAP: a level whose
# market's bids (this mode's, both sides, every level, its own included) would pass the USDT balance of the latest account snapshot is
# held back and looked at again this long on. Predict invalidates a market's bids past the balance (2,775 levels by 11-28 22:37, BTC
# 5-minute's ladder $1,296 a market against $830–1,260; 15 orders refused outright "余额不足"), and three refusals ended a level for its window
BALANCE_RETRY_MS = 60_000
REFUSAL_FIELDS = ("statusReason", "reason", "rejectReason", "rejectionReason", "cancelReason", "message")  # where an ended order's record may say why
FILLED_STATUSES = {"FILLED", "COMPLETED", "DONE", "MATCHED"}  # a record that says so without an amount filled: the whole order, by its own word
ERRORS_KEPT = 20          # the last problems kept with their time (/preopen check)
STUCK_MS = 15 * 60_000    # a withdrawn pair not cleared this long past its cancel time is announced (check_stuck)
STUCK_AGAIN_MS = 60 * 60_000  # ...and, while the same ones are not, again after this long
TAKEN_OFF_QUIET_MS, TAKEN_OFF_MOST_MS = 45_000, 180_000  # orders withdrawn on the website are told of once no more have been found for this long, or this long after the first (tell_taken_off)
TAKEN_OFF_AGAIN_MS = 30 * 60_000  # ...and the next ones this long after that notice at the soonest
LEFT_LIST_MS = 60 * 60_000        # an order's id is kept this long after it left the account's list (Controller.left_list)
LISTING_FIELDS = ("id", "conditionId", "status", "tradingStatus", "question", "outcomes")  # the details' fields the discovery reads
LISTING_FULL_FIELDS = (*LISTING_FIELDS, "feeRateBps", "isNegRisk", "isYieldBearing")  # ...and what the order itself needs: a category answer carrying them all is placed on without the details read (1.133.0)
SALT_TRIES = 50  # 1.155.56: how many attempts on from a level's last one place_pair looks for orders no record holds yet (one, or two, where any is held)
MAX_ATTEMPTS = 5       # a window's quotes that ended by its own failure, at most (a pair withdrawn before the start is quoted again under a new salt)
# 1.154.84 (the owner: "加多次数 改成5次，部署后前面的会重新挂"): 5, was 3 — a level that had used its three is quoted again (its strikes
# are counted afresh from the records at the start: 3 or 4 is under 5), the refused ones REFUSED_RETRY_MS after their refusal as before
BULK_MIN_IDS = 40        # more orders than this to withdraw at once (a pause, a settings change, the mode off) go in batches that wait out a rate limit (1.141.0)
BULK_WORKERS = 4         # ...holding at most this many of the cancel client's requests (live.PredictApi.PARALLEL: one left for a window at its cancel time)
CANCEL_PARALLEL = 8      # 1.155.41: a cancel time's batches, this many side by side (remove_pairs' one-try withdrawals)
CANCEL_SINGLES = 8       # 1.155.44: ...the single orders' removals (cancel_pair), this many at a time (the gate's eight, shared with the batches, before)...
CANCEL_SLOTS = 32        # ...and the cancel clients' requests in flight: two rounds of batches (the second asked for while the first is unanswered), the singles, the reads
CANCEL_ANSWER_S = 4      # 1.155.44: a removal in its window's last stretch waits this long for its answer (12 s before: live.API_TIMEOUT) — 0.2-0.6 s as a rule
CANCEL_LOOK_S = 0.02     # 1.155.44: the cancellation loop waits for the withdrawals it began no longer than its turn's sleep — this long at the least (answers)
CANCEL_TURN_S = 0.5      # the cancellation loop's turn comes round this often (its housekeeping, the looks due, the retries)...
CANCEL_WAKE_MIN_S = 0.002  # ...and sooner for a resting pair's cancel time (Controller.cancel_nap, 1.155.41) — never sooner than this after a turn
SKIPPED_KEEP = 2000      # 1.155.18 (P2-16): the windows not placed kept (Controller.skipped: the status names the last three) — half go past it
STOP_CANCEL_S = 600      # a controller that crashed withdraws for this long at most on its way out (was 12 s for any stop: a book of thousands mostly stayed)
DEAD_WITHDRAW_S = 30     # a crashed controller's withdrawal from an operator's command: this long at most, the command waiting (1.141.1)
BULK_REFUSED_MAX = 2     # a pair whose batch withdrawal stopped on a refusal of the request this often goes to the per-pair path (an id of its own Predict will not take)
FINALS_WAIT_MS = 30 * 60_000  # winding down: once nothing can rest, the withdrawn orders' final fills are read this long at most (the rest at the next start)
MAY_REST = {"open", "placing", "unknown", "prepared"}  # order states that may be on the book: sent, or being sent, for all we know
LOSS_STOP_KEY = "loss_stop"  # 1.155.12: the ledger's settings row holding the day this mode's own loss line tripped (Controller.keep_loss)
CARD_STOP_KEY = "card_stops"  # 1.155.24: ...and the one holding the cards whose own loss line tripped today (Controller.keep_card_stops)
# 1.155.54: a level withdrawn to be quoted again at half its shares needs this long before the entry cut-off: its last read (LATE_FILL_MS), its turn
# in a day's withdrawal, a discovery pass and its placement. Nearer than that it rests on as it is — withdrawn, the round would have nothing
HALF_AGAIN_MS = LATE_FILL_MS + 120_000
TAKEN_OFF_KEY, STUCK_KEY = "taken_off", "stuck_told"  # 1.155.51: ...and what the owner was last told of the orders others withdrew (tell_taken_off), and of the ones not cleared (check_stuck): a restart keeps them
# 1.155.53 — 急涨急跌时撤掉一边 (PREOPEN_BTC5_SURGE: Controller.check_surge; how far back, how much and how long before the start: core.PREOPEN_SURGE_*)
SURGE_GAP_S = 5      # a second without a price of its own goes by one at most this much older...
SURGE_FRESH_S = 2    # ...and once the price now is older than this it is read, beside the loop (read_btc)
SURGE_WARM_S = 45    # what the looks at a round will want is seen to from this long before the first of them
SURGE_READ_MS, SURGE_READ_MAX_MS = 2_000, 30_000  # Binance's 1-second candles are read this often at the most, after a failure twice as late each time
SURGE_DARK_ROUNDS = 2  # this many rounds on end most of whose looks had no price: the owner is told (price_dark)
FREE_REASONS = ("设置不同", "预挂模式停止", "到时撤单或真实交易暂停", "距涨停", "距跌停", "临停")  # withdrawals that were not the window's doing (counts_against)
MISS_STOP = 4          # discover: a card's coming windows are asked in start order; this many unlisted in a row end the card's full scan
READ_APART_MS = 400      # 1.155.47: a window whose read failed is asked again beside the passes (Controller.read_apart) this soon — by the fast poll's next pass...
READ_APART_SHARE = 20    # ...then after a twentieth of the time it has failed for, SKIP_RETRY_MS at the most: found that much late at worst
READ_APART_S = 0.5       # ...and while a pass lasts — at a start, minutes — one of them this often (apart_turns)
READ_AGAIN_S = 1.0       # a card whose pass a failed read ended is taken up again this long after, while other cards are still being read (probe_listings)
READ_DOUBT_MS = 30_000   # nobody answered: a pass goes past the windows that failed this often all the same (goes_past)
FULL_SCAN_MS = 60_000  # a full scan (up to MISS_STOP unlisted per card) this often; between them each card's first unlisted window alone is asked every poll
ARCHIVE_AFTER_MS = 2 * core.DAY_MS  # a finished quote that filled nothing leaves the working records this long after its window's end (archivable, Ledger.archive_old)
ARCHIVE_EVERY_MS = 3_600_000        # ...looked for at a start and then this often (Controller.archive; LiveBot.preopen_tidy while the mode is off)
ARCHIVE_CHUNK = 2_000               # ...this many a transaction: the first pass over an old ledger moves tens of thousands, and the file must not double for it
# 1.155.10 (outside audits, 12-04: B P2-07; the owner: "以后修时归档明细保留 30 天"): an archived record whose window started this long ago is
# deleted, its counts kept (Ledger.purge_archive) — looked for this often, PURGE_PAGE archived records read a transaction, for this long at most
PURGE_AFTER_MS = 30 * core.DAY_MS
PURGE_EVERY_MS = 300_000
PURGE_PAGE = 200
PURGE_BUDGET_S = 0.05
PURGED_KEY, PURGED_N_KEY, PURGE_AT_KEY = "archive_purged", "archive_purged_n", "archive_purge_at"  # the ledger's settings: their counts, how many, where the last pass stopped
ADOPT_CHUNK = 1000  # the records a start saves in one transaction (Controller.adopt, 1.154.42): a commit a thousand, not one each
RELEVEL_CHUNK = 400  # 1.155.55: ...and the fewest that move to another place in the ladder in one (Controller.relevel: whole rounds, so some more)
ADOPT_SLICE_S = 0.05  # 1.155.55: ...and how long it looks at them before the event loop has its turn (Controller.adopting)


class PriceTrail:
    """1.155.53: a pair's price second by second over the last minutes, for its move over the last PREOPEN_SURGE_BACK_S (move): the last price
    seen in each second (add), and the closes of Binance's 1-second candles where none was (fill)."""

    def __init__(self) -> None:
        self.at: dict[int, float] = {}  # second -> its price

    def add(self, ms: int, price: float) -> None:
        self.at[ms // 1000] = price
        self.trim()

    def fill(self, rows: Any) -> None:
        """Candles as Binance answers them (open time, open, high, low, close, …); a second that has a price keeps it."""
        for row in rows if isinstance(rows, list) else ():
            with contextlib.suppress(TypeError, ValueError, IndexError, KeyError):
                if (price := float(row[4])) > 0:
                    self.at.setdefault(int(row[0]) // 1000, price)
        self.trim()

    def trim(self) -> None:
        """What is past any look's reach let go of, by the latest second there is — whoever it came from (a push that stopped long ago adds none)."""
        if len(self.at) > 3 * core.PREOPEN_SURGE_BACK_S:
            oldest = max(self.at) - 2 * core.PREOPEN_SURGE_BACK_S
            self.at = {second: price for second, price in self.at.items() if second >= oldest}

    def near(self, second: int, within: int = SURGE_GAP_S) -> float | None:
        """The price at ``second`` — the last one before it, at most ``within`` seconds older, where it has none."""
        return next((self.at[s] for s in range(second, second - within - 1, -1) if s in self.at), None)

    def move(self, now_ms: int) -> float | None:
        """How far the price has come over the last PREOPEN_SURGE_BACK_S, as a share of what it was then; None while either end is not known."""
        now, then = self.near(now_ms // 1000), self.near(now_ms // 1000 - core.PREOPEN_SURGE_BACK_S)
        return now / then - 1 if now and then else None


def pulled_marks(pair: dict) -> list[tuple[dict, str, int]]:
    """1.155.53: the orders of a record let go of as BTC ran to their side (Controller.check_surge), in the order they were: the mark (when, on what move),
    the side, and when it was known off the book by that — 0: filled whole first, or still there at the round's cancel time. Not one
    Predict had ended before (refused)."""
    cancel, shares = int(pair.get("cancel_ms") or 0), pair_quote(pair)[1]
    out = [(mark, side, gone if (gone := int(o.get("gone_ms") or 0)) < cancel and float(o.get("filled") or 0) < shares - 1e-9 else 0)
           for side, o in (pair.get("orders") or {}).items() if (mark := o.get("pulled")) and not o.get("refused")]
    return sorted(out, key=lambda x: int(x[0]["at"]))


def pulled_words(pair: dict) -> str:
    """...in the exports' words: "开场前 62 秒撤涨（+0.31%）", "开场前 62 秒要撤涨，没撤到（+0.31%）"; "" for none."""
    return "；".join(f"开场前 {max(0, int(pair.get('start_ms') or 0) - int(mark['at'])) / 1000:.0f} 秒{'' if gone else '要'}撤{SIDE_WORDS.get(side, side)}"
                    f"{'' if gone else '，没撤到'}（{float(mark['move']):+.2%}）" for mark, side, gone in pulled_marks(pair))


def final_order(row: dict) -> bool:
    status = str(row.get("status") or "").upper()
    amount, filled = D(str(row.get("amount") or "0")), D(str(row.get("amountFilled") or "0"))
    return amount > 0 and (filled >= amount or status in {
        "FILLED", "MATCHED", "CANCELLED", "CANCELED", "EXPIRED", "INVALIDATED", "REJECTED", "FAILED", "CLOSED", "COMPLETED", "DONE", "SETTLED", "RESOLVED"})


def order_verified(order: dict) -> bool:
    """Whether the order's money is accounted for: never placed, or its final record read."""
    return order["state"] in NEVER_PLACED or order["state"] == "final"


Settings = core.PreopenSettings  # the settings live in Config (PREOPEN_*, the control page's values included): Settings.from_config(config)


def archivable(pair: dict, before_ms: int) -> bool:
    """Whether a record is history and nothing else (Ledger.archive_old): accounted and closed, its window over before
    ``before_ms``, every order ended in the ordinary way — its final record read, never sent, or refused outright, with no
    note of a doubt (an order given up on — never found by its hash, final only as known — stays among the known ones:
    Controller.known) — and nothing in it that anything but the review page's counts reads: no fill (no position, no
    P&L: fills_by_outcome, daily_pnl, the EV bets, the tally's fills), no official result (the tally's cross-check)."""
    return (bool(pair.get("accounted")) and pair.get("phase") == "closed" and int(pair.get("start_ms") or 0) > 0
            and settle_from(pair) < before_ms and not float(pair.get("pnl") or 0) and not pair.get("result")
            and all(o.get("state") in {"final", "not_sent", "rejected"} and float(o.get("filled") or 0) <= 0 and not o.get("note")
                    for o in (pair.get("orders") or {}).values()))


class Ledger:
    """No background writer or structural re-key: an acknowledged record is on disk.

    Audit PRE-LEDGER-GROWTH: ``rows`` (the table ``pairs``) are the working records — every one is loaded at a start and
    walked by the loops many times a second — and nothing ever left them: one record a window, a level and an attempt, for
    good (twenty cards at four levels: thousands a day). At 50,000 the start froze the bot for two seconds, the loops took
    a quarter of its event loop, a listing's burst of pairs took seconds to send, and the memory and the file only grew.
    The finished quotes that filled nothing now move to the table ``archive`` two days after their window (archive_old),
    whole, in the same file; only the review page reads them — once: after that it keeps their counts and reads the rows
    moved in since (ArchiveShare)."""
    rewrites = 0  # passes of this process (any ledger's) that replaced a record the archive already held: its rows did not only grow, and the counts kept of them are read afresh (ArchiveShare)

    def __init__(self, path: str, beside: bool = False):
        """``beside``: opened and read in another thread than the one it is used on (1.155.49, LiveBot.preopen_open) — handed over once it is
        read, and one thread's alone from then on."""
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=not beside)
        if self.conn.execute("PRAGMA page_count").fetchone()[0] == 0:
            # 1.155.18 (the sixth outside audit, P2-16): a new file hands the pages the archive's purge frees back to the disk (release_space);
            # a file made before keeps its own setting (a change needs a VACUUM of it all) and reuses them for what it writes next
            self.conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(f"PRAGMA wal_autocheckpoint={LOG_FOLD_PAGES}")
        # 1.155.18 (the sixth outside audit, P2-13): NORMAL, as the bot's own store — under WAL a commit is then kept through a crash or a
        # kill of the process (the case a redeploy is), only a power loss of the host may take the last ones back (never the file's
        # integrity); this mode's records of orders lost that way are its account's at the next start (unmanaged: the orphans' sweep).
        # FULL waited for the disk at every commit, on the event loop: three a pair placed, 2.2 s for a hundred pairs measured (38 ms now)
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("CREATE TABLE IF NOT EXISTS pairs (slug TEXT PRIMARY KEY, body TEXT NOT NULL)")
        self.conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, body TEXT NOT NULL)")
        self.conn.commit()
        self.rows: dict[str, dict] = {}  # (read below, once what indexes them is there)
        self.by_hash: dict[str, str] = {}  # order hash -> its record's key (holder); "" for a hash two records hold
        # 1.154.20 — what the loops walk instead of every record (11-17: 39,116 of them, 26,956 accounted and only history; the day's
        # P&L alone was summed over all of them a dozen times a second — withdrawing(), asked by every placement's gates and by the
        # cancellation loop — and with the other walks it held the event loop a quarter of the time: the model trader's orders and
        # the pushed books waited behind it). Both are kept by index() as a record is saved, and both hold MORE than what counts
        # now, never less: a record leaves them only when it is saved accounted / without a day's P&L, and whoever walks them
        # still judges each record as it stands (a pair accounted a moment ago and not saved yet is skipped by its own flag)
        self.working: dict[str, dict] = {}  # the records not accounted when last saved, in the records' own order (pending)
        self.scored: dict[str, dict[str, dict]] = {}  # Beijing day -> the records accounted that day with a P&L (day_pnl)
        self.scored_day: dict[str, str] = {}  # ...and the day each is filed under
        # 1.154.72: Beijing day -> the records with a P&L change learned that day, after the day they were accounted on (late_entries)
        self.late: dict[str, dict[str, dict]] = {}
        self.late_days: dict[str, tuple[str, ...]] = {}  # ...and the days each is filed under
        self.tries: dict[str, dict[str, int]] = {}  # record key (a window's level) -> its records' attempt + 1 each (attempt_after: the discovery's salt)
        self.tries_key: dict[str, str] = {}  # ...and the record key each record is filed under
        self.struck: dict[str, dict] = {}  # the records that counted against their window's MAX_ATTEMPTS when last saved (strikes)
        self.ids: dict[str, int] = {}  # order id -> how many records' orders carry it (known: Controller.unmanaged_rows)
        self.hashes: dict[str, int] = {}  # ...and their hashes (hash, api_hash), lower case
        self.marks: dict[str, tuple] = {}  # record -> (the ids, the hashes, the window, the market id, the tokens, the name) it was counted with
        self.windows: dict[str, int] = {}  # window -> its records here (the status's 已记录 N 场)
        self.markets: dict[str, int] = {}  # market id -> how many records are of it (market_names, 1.154.39)...
        self.tokens: dict[str, int] = {}  # ...outcome token -> how many records' orders name it...
        self.market_name: dict[str, str] = {}  # ...and the name each goes by: the record's last counted (a window's records share one)
        self.token_name: dict[str, str] = {}
        self.seq: dict[str, int] = {}  # a record's place in ``rows`` (its order of entry): what the walks' own order was
        self.seq_next = 0
        self.levels_moved = 0  # 1.155.55: the records moved to another place in the ladder since the file was opened (relevel; LiveBot.review_stamp)
        self.taken_off = 0  # ...and the resting pairs its starts found not as the settings say, and withdrew (adopting; live.ReviewWarm.off_book)
        # 1.154.22 — the model trader's positions check asks, once a minute, which outcomes hold a fill of this mode's not read for
        # certain yet and what this mode's orders filled these thirty days (unverified_outcomes, fills_by_outcome): two walks of
        # every record's orders, 78,000 of them on 11-18 — more than half of that check's time on the event loop
        self.unsure: dict[str, dict] = {}  # the records with an order sent whose fills were not known for certain when last saved
        self.filled: dict[str, dict] = {}  # the records an order of which had filled something when last saved, or has since (note_filled)
        # 1.155.62 — the settled ones (settled_pnl: accounted with a fill, the review's 已结算) as last saved, for the control page's bar and the
        # review page's tiles (money): a sum over every record that ever filled took 0.29 s of the event loop with 70,000 of them, and the
        # control page asks every five seconds. By the day each was accounted on: that day -> record -> its P&L...
        self.settled_days: dict[str, dict[str, float]] = {}
        self.settled_day: dict[str, str] = {}  # ...record -> the day it is filed under there...
        self.day_marks: dict[str, int] = {}  # ...day -> how often a record was filed under it, filed anew or taken out...
        self.day_lines: dict[str, tuple[int, dict]] = {}  # ...and day -> (that count, its line: day_line) as last worked out (money)...
        self.day_sums: dict[str, tuple[int, float]] = {}  # ...and (that count, its records' P&L together): the total is the days' sums
        # 1.155.58 — the review's sums (Sheet): the eight hours a window starts in (start_ms // SHIFT_MS) -> how often a record of theirs came, went
        # or was saved; and the sums made of them, each with that count as they were made
        self.touched: dict[int, int] = {}
        self.shifts: dict[int, tuple[int, dict]] = {}
        self.moved: collections.deque = collections.deque(maxlen=3)  # 1.155.49: the keys each of the last passes moved to the archive (index: one that comes back)
        self.archived_at = 0  # ...and when the last pass that ended was made (Controller: a start's is made as the file is read, opened_ledger)
        self.unordered = False  # a record put back among the working ones out of its place (never by this code: a test's): sorted again at the next walk
        self.unsaved: dict[str, None] = {}  # 1.155.43: the keys whose copy in the file is not what memory holds: a write of theirs failed (keep, drop, move)
        self.owed: dict[str, Any] = {}  # ...and the settings rows the file did not take, by name: an operator's pause or resume, a loss line's trip (put)
        # 1.154.43: read PARSE_CHUNK records at a call of the decoder (core.parse_rows: their keys the same strings — 55 a record,
        # 45,000 records: a quarter of what they took in memory were copies of the same few words), with the collector off
        # while they are read and indexed (core.gc_held) and what was read set aside (long-lived, none of it garbage: out of
        # the collector's way from now): 2.1–2.5 s of the event loop at every start (and at every setting changed on the
        # control page) for 45,000 records, a quarter of it the collector walking a heap that only grew. 1.154.44: the read
        # and the indexing under one hold, and set aside before the collector is on again (``aside``) — it was let on between
        # the two, and again before the setting aside: each time it walked what had just been read (167 + 37 ms at that size)
        with core.gc_held(aside=True):
            cursor = self.conn.execute("SELECT slug,body FROM pairs")
            while part := cursor.fetchmany(core.PARSE_CHUNK):
                self.rows.update(zip([slug for slug, _ in part], core.parse_rows([body for _, body in part])))
            signed = []
            for slug, row in self.rows.items():
                self.index(slug, row)
                orders = row.get("orders")
                if isinstance(orders, dict) and any(unsigned(o) is not o for o in orders.values()):
                    for order in orders.values():
                        drop_signature(order)  # 1.155.34 (S-06): an earlier version's — a record placed when the process died, say
                    signed.append(row)
        if signed:
            with self.conn:
                self.conn.executemany("UPDATE pairs SET body=? WHERE slug=?", [(stored(row), row["slug"]) for row in signed])
        self.purged_count = purged_rows(self.conn)  # 1.155.10: archived records deleted, their counts kept (purge_archive)
        self.archived_count = self.archive_count() + self.purged_count  # (the status says how many: those kept as counts alone too)
        self.held = bool(self.rows or self.archived_count)  # 1.155.46: the file's own records, told before any are handed over (inherit; LiveBot.preopen_blind_note)
        self.patience(WRITE_BUSY_MS)  # 1.155.46 (P1-005): from here on every write is the event loop's, a withdrawal waiting behind it

    def index(self, slug: str, row: dict) -> None:
        """A record's order hashes noted in by_hash (holder). A hash two records hold at once — a cloned record; never this
        code's own doing, the salt differs by window, level and attempt — is marked "": holder then walks the records,
        the first holder its answer as it always was. An entry naming a record that no longer holds the hash is replaced."""
        self.touch(row)
        for order in (row.get("orders") or {}).values():
            digest = order.get("hash")
            if not digest:
                continue
            kept = self.by_hash.get(digest)
            other = self.rows.get(kept) if kept and kept != slug else None
            if other is not None and any(o.get("hash") == digest for o in (other.get("orders") or {}).values()):
                self.by_hash[digest] = ""
            elif kept != "":
                self.by_hash[digest] = slug
        if slug not in self.seq:  # (its place in ``rows``: entered now, or loaded — a record saved again keeps its place there, and here)
            if any(slug in keys for keys in self.moved):
                Ledger.rewrites += 1  # (1.155.49: back from the archive, saved by a task that still had it: in both tables now, and counted there no more)
            self.seq[slug] = self.seq_next
            self.seq_next += 1
        if row.get("accounted"):
            self.working.pop(slug, None)
        elif slug not in self.working:
            if self.working and self.seq[slug] < self.seq[next(reversed(self.working))]:
                self.unordered = True  # back among the working records, out of its place: sorted at the next walk (pending)
            self.working[slug] = row
        else:
            self.working[slug] = row  # (the same key keeps its place; the row may be a new object: a test's, a reload's)
        orders = (row.get("orders") or {}).values()
        # (1.154.39: ...and its market and its orders' outcome tokens, by the record's name — market_names: what
        # LiveBot.live_known_markets walked every record's orders for, a quarter second a minute while a manual order rested)
        mid = str(row.get("market_id") or "")
        mark = (tuple(str(o["id"]) for o in orders if o.get("id")),
                tuple(str(o[k]).lower() for o in orders for k in ("hash", "api_hash") if o.get(k)), window_of(row), mid,
                tuple(t for o in orders if (t := order_token(o))),
                str(row.get("name") or row.get("slug") or mid))
        if self.marks.get(slug) != mark:
            self.unmark(slug)
            for i in mark[0]:
                self.ids[i] = self.ids.get(i, 0) + 1
            for h in mark[1]:
                self.hashes[h] = self.hashes.get(h, 0) + 1
            self.windows[mark[2]] = self.windows.get(mark[2], 0) + 1
            if mid:
                self.markets[mid] = self.markets.get(mid, 0) + 1
                self.market_name[mid] = mark[5]
            for t in mark[4]:
                self.tokens[t] = self.tokens.get(t, 0) + 1
                self.token_name[t] = mark[5]
            self.marks[slug] = mark
        key = record_key(row)
        if self.tries_key.get(slug, key) != key:
            self.untry(slug)
        self.tries.setdefault(key, {})[slug] = int(row.get("attempt") or 0) + 1
        self.tries_key[slug] = key
        if row.get("accounted") and row.get("phase") != "active" and counts_against(row):
            self.struck[slug] = row
        else:
            self.struck.pop(slug, None)
        try:
            # (1.154.76, P1-2: a pair whose P&L nets to 0 over its days still has its own day's part — +$5 that day, −$5 learned the next)
            scored = bool(float(row.get("pnl") or 0)) or bool(late_entries(row))
        except (TypeError, ValueError):
            scored = True  # (a figure that is no number: filed, and left for the sum to stumble on as the walk did — never here, in a save)
        day = str(row.get("accounted_day") or "") if scored else ""
        was = self.scored_day.get(slug, "")
        if was and was != day:
            self.scored.get(was, {}).pop(slug, None)
            if not self.scored.get(was):
                self.scored.pop(was, None)
            self.scored_day.pop(slug, None)
        if day:
            self.scored.setdefault(day, {})[slug] = row
            self.scored_day[slug] = day
        days = tuple(sorted({d for d, _ in late_entries(row)}))
        if self.late_days.get(slug, ()) != days:
            self.unlate(slug)
            for d in days:
                self.late.setdefault(d, {})[slug] = row
            if days:
                self.late_days[slug] = days
        else:
            for d in days:
                self.late[d][slug] = row  # (the row may be a new object: a test's, a reload's)
        unsure = filled = False
        for o in orders:
            if not o.get("index_set"):
                continue
            unsure = unsure or (o.get("state") != "prepared" and o.get("state") not in NEVER_PLACED and o.get("state") != "final")  # (not order_verified)
            try:
                filled = filled or float(o.get("filled") or 0) > 0
            except (TypeError, ValueError):
                filled = True  # (no number: filed, and left for the sum to stumble on as the walk did)
        for held, on in ((self.unsure, unsure), (self.filled, filled)):
            if on:
                held[slug] = row
            else:
                held.pop(slug, None)
        self.file_settled(slug, settled_pnl(row), str(row.get("accounted_day") or ""))

    def file_settled(self, slug: str, pnl: float | None, day: str = "") -> None:
        """1.155.62: a record among the settled ones (settled_days) as it stands now — ``pnl`` its P&L, None where it is not one (not
        accounted, no fill; or gone: unindex) — under the day it was accounted on. Its day's line is worked out anew (day_marks)."""
        was = self.settled_day.pop(slug, None)
        if was is not None:
            held = self.settled_days.get(was)
            if held is not None:
                held.pop(slug, None)
                if not held:
                    del self.settled_days[was]
            self.day_marks[was] = self.day_marks.get(was, 0) + 1
        if pnl is not None:
            self.settled_days.setdefault(day, {})[slug] = pnl
            self.settled_day[slug] = day
            self.day_marks[day] = self.day_marks.get(day, 0) + 1

    def note_filled(self, row: dict) -> None:
        """A fill just written onto an order of ``row``, before the record is saved (Controller.apply_fill): among the filled
        ones from now. A fill is applied where it is read and the record saved after the reads that follow — the other
        side's, the final records' (monitor_pair, settle_pair) — and the model trader's positions check may run in between:
        told the mode's fills without this one, with the order already read final (so no longer "not read yet" either), it
        took those shares for unexplained and could book them onto an order of its own (the double count of 1.131.5)."""
        slug = str(row.get("slug") or "")
        if slug and self.rows.get(slug) is row:
            self.filled[slug] = row
            self.touch(row)

    def touch(self, row: dict) -> None:
        """1.155.58: a record came, went or is not what it was: the review's sums of its shift stand no more (Sheet.stale)."""
        n = int(row.get("start_ms") or 0) // SHIFT_MS
        self.touched[n] = self.touched.get(n, 0) + 1

    def sheet(self) -> Sheet:
        """1.155.58: the records as they are now, for one build of the review's data."""
        if not self.in_step():
            self.reindex()
        return Sheet(list(self.rows.values()), self)

    SUMMED_LEFT = 8  # so many shifts at the most whose sums are to be made anew (summed: the days now on, an archive pass)

    def summed(self) -> bool:
        """Whether the review's sums stand (shifts) but for a few shifts: a table over every day is next to nothing then. Before a build has
        made them, or after everything moved, it would make them all, in one piece where it is not made in slices."""
        if not self.in_step():
            return False
        left = sum(1 for n, mark in self.touched.items() if (kept := self.shifts.get(n)) is None or kept[0] != mark)
        return left <= self.SUMMED_LEFT

    def unsure_rows(self) -> list[dict]:
        """The records with an order sent whose fills were not known for certain when last saved: every record
        unverified_outcomes would name an outcome of is among them (a record is judged there as it stands)."""
        if not self.in_step():
            self.reindex()
        return list(self.unsure.values())

    def filled_rows(self, markets: Any = None) -> list[dict]:
        """The records an order of which had filled something when last saved or has had a fill written onto it since
        (note_filled), in the order ``rows`` holds them: fills_by_outcome over them sums what it summed over every record,
        term for term. ``markets`` (1.155.58): those market ids' alone."""
        if not self.in_step():
            self.reindex()
        held = self.filled.items() if markets is None else [kv for kv in self.filled.items() if str(kv[1].get("market_id") or "") in markets]
        return [row for _, row in sorted(held, key=lambda kv: self.seq[kv[0]])]

    def unindex(self, slug: str, row: dict) -> None:
        """A record leaving ``rows`` (deleted, renamed, archived): its entries in by_hash go with it."""
        self.touch(row)
        for order in (row.get("orders") or {}).values():
            if order.get("hash") and self.by_hash.get(order["hash"]) == slug:
                del self.by_hash[order["hash"]]
        self.seq.pop(slug, None)
        self.working.pop(slug, None)
        self.unsure.pop(slug, None)
        self.filled.pop(slug, None)
        self.struck.pop(slug, None)
        self.file_settled(slug, None)
        self.untry(slug)
        self.unmark(slug)
        if was := self.scored_day.pop(slug, ""):
            self.scored.get(was, {}).pop(slug, None)
            if not self.scored.get(was):
                self.scored.pop(was, None)
        self.unlate(slug)

    def unlate(self, slug: str) -> None:
        """A record out of the days its late P&L changes are filed under (late_entries)."""
        for d in self.late_days.pop(slug, ()):
            self.late.get(d, {}).pop(slug, None)
            if not self.late.get(d):
                self.late.pop(d, None)

    def unmark(self, slug: str) -> None:
        mark = self.marks.pop(slug, None)
        if mark is None:
            return
        for held, keys in ((self.ids, mark[0]), (self.hashes, mark[1]), (self.windows, (mark[2],))):
            for k in keys:
                if held.get(k, 0) <= 1:
                    held.pop(k, None)
                else:
                    held[k] -= 1
        for held, names, keys in ((self.markets, self.market_name, (mark[3],) if mark[3] else ()), (self.tokens, self.token_name, mark[4])):
            for k in keys:
                if held.get(k, 0) <= 1:  # its last record: the market (the token) is none of this ledger's any more
                    held.pop(k, None)
                    names.pop(k, None)
                else:
                    held[k] -= 1

    def market_names(self) -> tuple[dict[str, str], dict[str, str]]:
        """(market id -> name, outcome token -> name) over every record, as each was when last saved — a record's market and
        its orders' tokens are set before its first save and never change: what a walk of ``rows`` and their orders gives
        (LiveBot.live_known_markets: the orphan sweep asked for it every minute while an unrecorded order rested — a manual
        one, on a market that is none of the bot's — and the walk of 40,000 records' orders held the event loop 0.3 s each
        time, 11-24). The dicts are the index's own: read, never changed."""
        if not self.in_step():
            self.reindex()
        return self.market_name, self.token_name

    def known(self) -> tuple[dict[str, int], dict[str, int]]:
        """The ids and the hashes (lower case) of every record's orders, as they were when each record was last saved: an
        order's hash is saved before the order is sent and its id with the answer, so an order on the account's list is
        found by either. (Counted, not sets: for a membership test.)"""
        if not self.in_step():
            self.reindex()
        return self.ids, self.hashes

    def untry(self, slug: str) -> None:
        key = self.tries_key.pop(slug, None)
        if key is not None and (held := self.tries.get(key)) is not None:
            held.pop(slug, None)
            if not held:
                del self.tries[key]

    def reindex(self) -> None:
        """Every index made again from ``rows`` as they stand (a test that put records in by hand; index and unindex keep them
        in step otherwise)."""
        self.by_hash, self.working, self.scored, self.scored_day, self.seq, self.seq_next, self.unordered = {}, {}, {}, {}, {}, 0, False
        self.late, self.late_days = {}, {}
        self.tries, self.tries_key, self.struck = {}, {}, {}
        self.ids, self.hashes, self.marks, self.windows = {}, {}, {}, {}
        self.markets, self.tokens, self.market_name, self.token_name = {}, {}, {}, {}
        self.unsure, self.filled = {}, {}
        self.settled_days, self.settled_day, self.day_marks, self.day_lines, self.day_sums = {}, {}, {}, {}, {}
        self.shifts = {}
        for slug, row in self.rows.items():
            self.index(slug, row)

    def attempt_after(self, key: str, default: int = 0) -> int:
        """The attempt after a record key's last record, the superseded ones included (the discovery's ``attempts``): an
        attempt that left no record is not reused — its salt would be the first attempt's."""
        if not self.in_step():
            self.reindex()
        held = self.tries.get(key)
        return max(held.values()) if held else default

    def window_rows(self, slug: str) -> list[dict]:
        """1.155.10: a window's records — every level's key (core.PREOPEN_MAX_LEVELS of them), superseded ones included — by
        the index the attempts are kept in, not a walk of every record (Controller.wanted_levels, a window with a level to quote)."""
        if not self.in_step():
            self.reindex()
        return [self.rows[name] for level in range(core.PREOPEN_MAX_LEVELS)
                for name in self.tries.get(slug if level == 0 else f"{slug}#{level}", ()) if name in self.rows]

    def last_rounds(self, rows: list[dict], n: int, wanted: Any) -> tuple[list[dict], int]:
        """The records ``wanted`` of the last ``n`` rounds that have one — every level of theirs, in no order — and how many rounds those
        are; ``rows``: this ledger's, the last round's at the end. (Controller.timing_line: "最近 20 场" once took the last 20 records, three
        rounds of seven levels.) 1.155.55: the walk ends at the n-th round, whose records the attempts' index names (window_rows): it went
        on through every record there is, three times over — 0.2 s of the event loop at each /preopen with 70,000 of them."""
        rounds: set[str] = set()
        for p in reversed(rows):
            if wanted(p):
                rounds.add(window_of(p))
                if len(rounds) == n:
                    break
        return [p for name in rounds for p in self.window_rows(name) if wanted(p)], len(rounds)

    def latest(self, key: str) -> tuple[dict, int]:
        """1.155.55: a level's (record_key) latest record — its highest attempt, of equal ones the first in ``rows`` — and the place there of
        its first one: what a walk of every record that keeps each level's latest finds, and where it comes to the level (Controller.unquotable)."""
        held = self.tries[key]
        return self.rows[min(held, key=lambda name: (-held[name], self.seq[name]))], min(self.seq[name] for name in held)

    def strikes(self) -> dict[str, int]:
        """window_strikes of every record, from the few that counted against their window when last saved (a record is
        judged as it stands: one marked free since counts no more)."""
        if not self.in_step():
            self.reindex()
        return window_strikes(self.struck.values())

    def in_step(self) -> bool:
        """Whether the indexes cover ``rows`` as they are: every record that came in or left through this class did (save,
        save_many, delete, rename, archive_old), so a count that differs means records were put in or taken out by hand."""
        return len(self.seq) == len(self.rows)

    def pending(self) -> list[dict]:
        """The records not accounted when last saved — every record that is not accounted now is among them — in the order
        ``rows`` holds them: what a walk of ``rows`` that skips the accounted ones would have gone through, without the
        accounted ones' tens of thousands. Whoever walks it still skips a record by its own flag."""
        if not self.in_step():
            self.reindex()
        if self.unordered:
            self.working = dict(sorted(self.working.items(), key=lambda kv: self.seq[kv[0]]))
            self.unordered = False
        return list(self.working.values())

    def day_pnl(self, day: str) -> float:
        """The P&L of the records accounted on a Beijing day: the sum a walk of every record made (Controller.daily_pnl), term
        for term and in the same order, over the day's records that have one — a record without a P&L added 0.0 there."""
        if not self.in_step():
            self.reindex()
        held, late = self.scored.get(day), self.late.get(day)
        if not held and not late:
            return 0.0
        # 1.154.72 (an outside audit, P1-1): a P&L change learned on a later day (late_entries: a fill read after the pair was
        # settled — Controller.late_fill) counts on that day and not on the pair's own: the stop of the day it became known
        # sees it, and the days together still add up to each pair's one P&L. A pair without one adds its P&L as before
        order = lambda kv: self.seq[kv[0]]
        total = sum(float(p.get("pnl") or 0) - sum(x for _, x in late_entries(p)) for _, p in sorted((held or {}).items(), key=order)
                    if p.get("accounted_day") == day)
        if late:
            total += sum(x for _, p in sorted(late.items(), key=order) for d, x in late_entries(p) if d == day)
        return total

    def day_pnl_by_card(self, day: str) -> dict[str, float]:
        """1.155.24: day_pnl apart by card (a record's ``key``: "BTC-5M") — the same records and the same terms, each card's summed in
        the order day_pnl sums them; a card with nothing accounted that day is not in it. Each card's own loss line is judged by it
        (Controller.check_card_stops)."""
        if not self.in_step():
            self.reindex()
        held, late = self.scored.get(day), self.late.get(day)
        out: dict[str, float] = {}
        if not held and not late:
            return out
        order = lambda kv: self.seq[kv[0]]
        for _, p in sorted((held or {}).items(), key=order):
            if p.get("accounted_day") == day:
                key = str(p.get("key") or "")
                out[key] = out.get(key, 0.0) + (float(p.get("pnl") or 0) - sum(x for _, x in late_entries(p)))
        for _, p in sorted((late or {}).items(), key=order):
            key = str(p.get("key") or "")
            for d, x in late_entries(p):
                if d == day:
                    out[key] = out.get(key, 0.0) + x
        return out

    def money(self, days: Iterable[str] = ()) -> dict:
        """1.155.62 (the owner, 01-02, of the control page's and the review page's figures: "改成一致") — money_lines of the records without
        a walk of them: ``total``, the settled records' count and P&L off settled_days (each day's sum kept while none of its records is
        filed anew — day_marks: some tens of microseconds for 70,000 records where the walk took 0.29 s, and the control page asks
        every five seconds), and for each of ``days`` its line (day_line over the day's own records, kept likewise) with the day's
        stop's own P&L (day_pnl: term for term), so that the review page's 今天 is the control page's 今日."""
        if not self.in_step():
            self.reindex()
        total = 0.0
        for day, held in self.settled_days.items():
            mark = self.day_marks.get(day, 0)
            had = self.day_sums.get(day)
            if had is None or had[0] != mark:
                had = self.day_sums[day] = (mark, sum(held.values()))
            total += had[1]
        out: dict = {"total": {"settled": len(self.settled_day), "pnl": total}, "days": {}}
        for day in map(str, days):
            mark = self.day_marks.get(day, 0)
            kept = self.day_lines.get(day)
            if kept is None or kept[0] != mark:
                rows = [row for slug in self.settled_days.get(day, ()) if (row := self.rows.get(slug)) is not None]
                kept = self.day_lines[day] = (mark, day_line(rows))
            out["days"][day] = {**kept[1], "pnl": self.day_pnl(day)}
        return out

    def day_rebate(self, day: str) -> float:
        """1.155.20: the maker rebate (pair_rebate) on the fills of the records accounted on a Beijing day. 1.155.46 (the tenth outside
        review, P3-001): over the records with a fill, not the ones day_pnl sums — those with a P&L: 24 and 26 shares filled at 48¢ and
        the 24's side won is $24.00 paid and $24.00 back, a P&L of nothing, and its rebate was left out (the review page had it)."""
        if not self.in_step():
            self.reindex()
        return sum(pair_rebate(p) for p in self.filled.values() if p.get("accounted_day") == day)

    def holder(self, digest: str) -> dict | None:
        """The record one of whose orders has this hash (Controller.before_send). By the index: the walk it replaces went
        through every record from the oldest to the one being sent, the newest, four times a pair (Audit
        PRE-LEDGER-GROWTH). Whenever the index does not answer for certain — no entry, an entry whose record does not hold
        the hash, a hash two records hold — the walk itself, so the answer is the one it always gave."""
        row = self.rows.get(self.by_hash.get(digest) or "")
        if row is not None and any(o.get("hash") == digest for o in row["orders"].values()):
            return row
        return next((p for p in self.rows.values() if any(o.get("hash") == digest for o in p["orders"].values())), None)

    def side_of(self, digest: str) -> str:
        """The outcome an order of this hash bids on, "up" | "down"; "" when the index names no record holding it (a word in a
        list, /live orders: never worth holder's walk)."""
        row = self.rows.get(self.by_hash.get(digest) or "") or {}
        return next((side for side, o in (row.get("orders") or {}).items() if o.get("hash") == digest), "")

    def save(self, row: dict) -> None:
        try:
            body = stored(row)
            with self.conn:
                self.conn.execute("INSERT INTO pairs VALUES (?,?) ON CONFLICT(slug) DO UPDATE SET body=excluded.body", (row["slug"], body))
        finally:
            # 1.154.76 (an outside audit, P1-2): the record in memory is what its caller made it, written or not — indexed as it stands.
            # A write that failed left it out of the indexes: a pair settled (accounted, its loss) gone from day_pnl and its
            # reservation freed, until a restart read the file's older copy. (The error goes on to the caller as before)
            self.rows[row["slug"]] = row
            self.index(row["slug"], row)

    def hold(self, row: dict) -> None:
        """A record among the working ones — and in every index — before its first save (1.154.42, Controller.place_pair): the
        pair's gates find it by its orders' hashes (before_send: holder) and its money is counted (risk) from here, and the
        save that follows, in the same turn of the loop, writes it as the gates left it. Until 1.154.42 it was saved to get it
        here and saved again a few lines on: two commits (synchronous=FULL: two waits for the disk, on the event loop) before
        either order could go out. Nothing of it is on disk until that save; nothing of it is sent before."""
        self.rows[row["slug"]] = row
        self.index(row["slug"], row)

    def unhold(self, slug: str) -> None:
        """A record held (hold) whose first save failed, out of ``rows`` and every index again (1.154.72, an outside audit, P1-6):
        nothing of it is on disk (the transaction rolled back) and nothing of it was sent — the requests go out only after that
        save. Left there, it kept its money reserved (risk) and its window placed: the queue's retry found the window in the
        records and dropped it, the next windows found the budget spoken for, and no order went out at all."""
        row = self.rows.pop(slug, None)
        if row is not None:
            self.unindex(slug, row)

    def save_many(self, rows: list[dict]) -> None:
        """Several records in one transaction (1.141.0: a batch withdrawal touches thousands — one commit, not one each)."""
        if not rows:
            return
        try:
            with self.conn:
                self.conn.executemany("INSERT INTO pairs VALUES (?,?) ON CONFLICT(slug) DO UPDATE SET body=excluded.body",
                                      [(row["slug"], stored(row)) for row in rows])
        finally:
            for row in rows:  # (1.154.76, P1-2: indexed as they stand, written or not — save)
                self.rows[row["slug"]] = row
                self.index(row["slug"], row)

    def keep(self, rows: dict | list[dict] = ()) -> Exception | None:
        """1.155.43 (a whole-project audit, P2-010): ``rows`` written as save (one record) or save_many (a list) writes them, for
        what has happened already — an order answered, withdrawn, filled, settled. A file that cannot be written (a full disk, an
        I/O error, a lock) takes none of that back, so its error is the answer here, not an exception; None: everything is
        written. The records in memory are what their callers made them (save's own finally); their keys are noted (unsaved) and
        go with the next write that can — this one's, or the cancellation loop's (Controller.write_again). The error went on to
        the caller, and from the cancellation loop it ended the mode: one write that failed, once, withdrew every order on
        the book, and the mode did not come back by itself. The one write that stays strict is a pair's first
        (Controller.place_pair: save) — no order goes out without its record on disk. A ledger already closed (a stopped
        controller's: LiveBot.preopen_start_failed) is no file that refuses: its error is raised, as it was."""
        try:
            if isinstance(rows, dict):
                self.save(rows)
            else:
                self.save_many(rows)
            if self.owes:
                self.catch_up()
        except sqlite3.ProgrammingError:
            raise
        except (sqlite3.Error, OSError) as error:
            self.unsaved.update(dict.fromkeys(str(row["slug"]) for row in ([rows] if isinstance(rows, dict) else rows)))
            return error
        return None

    def note(self, rows: dict | list[dict]) -> None:
        """keep without asking the file (1.155.46, P1-005: Controller.asks — it is locked, and was asked a moment ago): in memory and in
        every index as a write that failed leaves them, their keys owed."""
        rows = [rows] if isinstance(rows, dict) else rows
        for row in rows:
            stored(row)  # (a record that cannot be written because of itself is raised here, as its write raises it: never owed)
        for row in rows:
            slug = str(row["slug"])
            self.rows[slug] = row
            self.index(slug, row)
            self.unsaved[slug] = None

    def left(self) -> dict[str, str | None]:
        """1.155.46 (the tenth outside review, P1-001): the records whose copy in the file is not what memory holds (unsaved), for the
        next controller on this file (inherit): key -> the record as it would be written, None for one gone from here (deleted,
        renamed, archived). The settings rows went over since 1.155.43 (owed), the records did not: the next controller read the
        file's older copies — a loss learned while it refused its writes gone from the day's P&L, the loss lines judged without it."""
        return {slug: stored(self.rows[slug]) if slug in self.rows else None for slug in self.unsaved}

    def inherit(self, left: dict[str, str | None]) -> None:
        """left()'s records over the ones just read off the file, before anything is judged by them (Controller's constructor) — and
        still owed: written with the first write that gets through. All of them in ``rows`` before any is indexed: a record that
        took another's key is told from it by its hashes, whichever comes first (index)."""
        rows = {slug: json.loads(body) for slug, body in left.items() if body is not None}
        for slug in left:
            if slug not in rows and (gone := self.rows.pop(slug, None)) is not None:
                self.unindex(slug, gone)
        self.rows.update(rows)
        for slug, row in rows.items():
            self.index(slug, row)
        self.unsaved.update(dict.fromkeys(left))

    @property
    def owes(self) -> bool:
        """Whether memory holds something the file does not yet: a record whose write failed, a pause, a loss line's trip (put)."""
        return bool(self.unsaved or self.owed)

    def owed_text(self) -> str:
        """3 条记录的改动、手动暂停; "" with nothing owed."""
        words = {"paused": f"手动{'暂停' if self.owed.get('paused') else '恢复'}", LOSS_STOP_KEY: "当日止损的状态", CARD_STOP_KEY: "单张卡止损的状态"}
        return "、".join([*([f"{len(self.unsaved)} 条记录的改动"] if self.unsaved else []), *(words.get(name, name) for name in self.owed)])

    def catch_up(self) -> None:
        """What writes that failed left behind (owes), in one transaction: of each key what memory holds now — its record, or
        none (deleted, renamed or archived meanwhile) — and the settings rows (put)."""
        keys = list(self.unsaved)
        with self.conn:
            self.conn.executemany("DELETE FROM pairs WHERE slug=?", [(slug,) for slug in keys if slug not in self.rows])
            self.conn.executemany("INSERT INTO pairs VALUES (?,?) ON CONFLICT(slug) DO UPDATE SET body=excluded.body",
                                  [(slug, stored(self.rows[slug])) for slug in keys if slug in self.rows])
            self.conn.executemany("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body",
                                  [(name, json.dumps(value)) for name, value in self.owed.items()])
        self.unsaved.clear()
        self.owed.clear()

    def drop(self, slug: str, ask: bool = True) -> Exception | None:
        """delete, whatever the file does (keep, 1.155.43): the record leaves memory, its row in the file with the next write that can.
        ``ask`` False (1.155.46): the file not asked (note)."""
        error = None
        if ask:
            try:
                self.delete(slug)
                return None
            except (sqlite3.Error, OSError) as refused:
                error = refused
        row = self.rows.pop(slug, None)
        if row is not None:
            self.unindex(slug, row)
        self.unsaved[slug] = None
        return error

    def move(self, moves: list[tuple[str, str]], ask: bool = True) -> Exception | None:
        """rename_many, whatever the file does (keep, 1.155.43): the records take their new keys in memory, the file with the next
        write that can. ``ask`` False (1.155.46): the file not asked (note)."""
        error = None
        if ask:
            try:
                self.rename_many(moves)
                return None
            except (sqlite3.Error, OSError) as refused:
                error = refused
        self.unsaved.update(dict.fromkeys(slug for move in moves for slug in move))
        self.rekey([(slug, new_slug, self.rows[slug]) for slug, new_slug in moves])
        return error

    def patience(self, ms: int) -> None:
        """How long a write waits for another program's lock on the file before it is refused (1.155.43: WRITE_BUSY_MS)."""
        self.conn.execute(f"PRAGMA busy_timeout={int(ms)}")

    def writable(self, now_ms: int) -> Exception | None:
        """Whether the file takes a write, asked with a value of its own (1.155.43): None when it does, else its error."""
        try:
            self.kept(WRITE_PROBE_KEY, now_ms)
        except (sqlite3.Error, OSError) as error:
            return error
        return None

    def delete(self, slug: str) -> None:
        """A pair none of whose orders was ever sent (the rate limiter refused the first request): no record, so a later
        poll places the window afresh — the same signed orders, their salt being deterministic."""
        with self.conn:
            self.conn.execute("DELETE FROM pairs WHERE slug=?", (slug,))
        row = self.rows.pop(slug, None)
        if row is not None:
            self.unindex(slug, row)

    def rename(self, slug: str, new_slug: str) -> None:
        """A record stepping aside (its window quoted again under a new attempt): kept, under a key that is not the window's."""
        row = self.rows.pop(slug)
        row["slug"] = new_slug
        with self.conn:
            self.conn.execute("DELETE FROM pairs WHERE slug=?", (slug,))
            self.conn.execute("INSERT INTO pairs VALUES (?,?) ON CONFLICT(slug) DO UPDATE SET body=excluded.body", (new_slug, stored(row)))
        self.unindex(slug, row)
        self.rows[new_slug] = row
        self.index(new_slug, row)

    def rename_many(self, moves: list[tuple[str, str]]) -> None:
        """Several records stepping aside in one transaction (1.154.42): a window quoted again renames each of its levels'
        records — seven commits back to back for seven levels (rename), a disk wait each on the event loop. The records
        end as the file holds them: every one out of its place first, then each in at the end, in the order given.

        1.155.10 (outside audits, 12-04: the relevel swap): in memory the moves were made one after another, while the file
        deletes them all and then writes them all. Two records trading places (relevel: #1 to #2 and #2 to #1 — a level kept
        as placed, PREOPEN_KEEP_PLACED, out of the ladder's price order) lost one: the first move put its record where the
        second's stood, and the second took that one out again. The lost pair rested on Predict with no record in memory —
        not withdrawn at its cancel time, its fills never read, its level quoted again beside it — until the orphan sweep."""
        if not moves:
            return
        moved = [(slug, new_slug, self.rows[slug]) for slug, new_slug in moves]
        with self.conn:  # (on disk first, as each is written under its new key: a write that fails leaves the records where they were)
            self.conn.executemany("DELETE FROM pairs WHERE slug=?", [(slug,) for slug, _, _ in moved])
            self.conn.executemany("INSERT INTO pairs VALUES (?,?) ON CONFLICT(slug) DO UPDATE SET body=excluded.body",
                                  [(new_slug, stored({**row, "slug": new_slug})) for _, new_slug, row in moved])
        self.rekey(moved)

    def rekey(self, moved: list[tuple[str, str, dict]]) -> None:
        """rename_many's part in memory: every record out of its place, then each in under its new key."""
        for slug, _, row in moved:
            self.rows.pop(slug)
            self.unindex(slug, row)
        for _, new_slug, row in moved:
            row["slug"] = new_slug
            self.rows[new_slug] = row
            self.index(new_slug, row)

    def archive_old(self, now_ms: int) -> int:
        """The records that are history only (archivable: accounted, closed, every order ended in the ordinary way, nothing
        filled, no result, the window over ARCHIVE_AFTER_MS ago) moved from ``pairs`` to ``archive`` and out of ``rows``;
        how many. Whole and in the same file — nothing is deleted (putting one back is one INSERT … SELECT) — a chunk a
        transaction: in the archive and out of ``pairs`` together, or neither.

        Why nothing else misses them: such a window started days ago, so it is never quoted again (candidate_problem) and
        its attempts and failures (the salt, MAX_ATTEMPTS) are asked for by nothing; its orders are final or were never
        placed, so the account can show none of them open (known, account); with no fill it has no position, no P&L and
        no bet (fills_by_outcome, daily_pnl, cards_today — today's windows — the EV, the tally). A card's latest window
        stays whatever its age: the listing horizon a controller reads off the records at a start is as it was.

        What does change: the status counts and measures the working records (实测: the last two days' and the windows not
        over); and two readers of ``rows`` in live.py find an archived record no more. /live cancel <order id> with the id
        of an archived record's order (LiveBot.live_cancel_command) used to withdraw that window's pair and pause this
        mode: the id is nobody's now ("没有订单号为 … 的真实挂单") and nothing is paused. And a market whose only records
        are archived is none of this bot's markets any more (LiveBot.live_known_markets: live_orphan_sweep withdraws an
        open order nobody recorded when it is on one of them, and only reports it otherwise). Neither is missed: an
        archived record's window ended two days ago and more — its market is over — and its own orders' signatures
        expired before the window began, so nothing of it can rest."""
        latest: dict[str, int] = {}
        for p in self.rows.values():
            key = str(p.get("key") or "")
            latest[key] = max(latest.get(key, 0), int(p.get("start_ms") or 0))
        before = now_ms - ARCHIVE_AFTER_MS
        self.moved.append(set())
        gone = [slug for slug, p in self.rows.items() if archivable(p, before) and int(p.get("start_ms") or 0) < latest[str(p.get("key") or "")]]
        if gone:  # the table is made by the first move, not at a start: opening a ledger writes nothing it did not write before
            with self.conn:
                self.conn.execute("CREATE TABLE IF NOT EXISTS archive (slug TEXT PRIMARY KEY, body TEXT NOT NULL)")
        for at in range(0, len(gone), ARCHIVE_CHUNK):
            part = gone[at:at + ARCHIVE_CHUNK]
            with self.conn:
                # 1.155.10 (outside audits, 12-04: A §4 (c)): the records the archive did not hold counted as they go in (the insert's
                # own count), not the archive counted whole before and after every chunk — two scans of a table of hundreds of
                # thousands of rows, an hourly pass on the cancellation loop's turn
                added = self.conn.executemany("INSERT INTO archive VALUES (?,?) ON CONFLICT(slug) DO NOTHING",
                                              ((slug, stored(self.rows[slug])) for slug in part)).rowcount
                if added != len(part):
                    # a record the archive held already — saved again after its move by a task that still had it — replaced there, in
                    # place, as it always was (the insert above left it). 1.154.53: ...and said in the file itself, with the rows, in
                    # one transaction: the counts kept of the archive across a restart (share_save) are the archive's only while none
                    # of its rows was replaced in place
                    self.conn.executemany("UPDATE archive SET body=? WHERE slug=?", ((stored(self.rows[slug]), slug) for slug in part))
                    share_gen_bump(self.conn)
                self.conn.executemany("DELETE FROM pairs WHERE slug=?", ((slug,) for slug in part))
            for slug in part:  # (on disk first: a chunk that could not be written leaves its records where they were)
                self.unindex(slug, self.rows.pop(slug))
            self.moved[-1].update(part)
            self.archived_count += added
            if added != len(part):
                Ledger.rewrites += 1
        self.archived_at = now_ms
        return len(gone)

    def purge_archive(self, now_ms: int, budget_s: float = PURGE_BUDGET_S) -> int:
        """1.155.10 (outside audits, 12-04: B P2-07; the owner: "以后修时归档明细保留 30 天"): the archived records of the windows that
        started PURGE_AFTER_MS ago and more deleted, what the review's tables count of them kept — records, windows, withdrawn,
        orders sent, by every line (ArchiveShare's own counts, in the file's settings: purged_share), written in the transaction
        that deletes them; ShareWork counts the archive on top of them. The archive kept every record whole for good: 14,000
        a day, 20–60 MB of file, read by nothing but those counts.

        A window at a time and whole (the review counts a window once over its records): none of a window that still has a
        working record — a level with a fill never leaves them, and the review learns which lines that window's archived
        records are on from the records themselves (ArchiveShare.learn) — nor of one holding a record that is no plain
        withdrawn quote (ArchiveShare.quote): those stay as they are. The archive is gone through in its own order (its rowids:
        the order the records were moved in, near enough their windows'), on from where the last pass stopped (PURGE_AT_KEY),
        up to the first record not that old; PURGE_PAGE records a transaction, for ``budget_s`` at most a pass. Nothing while
        the archive, with what was deleted before, is no more than the review reads record by record when its counts are not
        ready (SHARE_LOOP_ROWS, LiveBot.PREOPEN_ARCHIVE_WALK: that walk could not count what is gone). How many were deleted."""
        if self.archived_count <= SHARE_LOOP_ROWS or not self.has_archive():
            return 0
        if not self.in_step():
            self.reindex()  # (the working records' windows: self.windows)
        began, cutoff, done = time.perf_counter(), now_ms - PURGE_AFTER_MS, 0
        saved = at = int(self.kept(PURGE_AT_KEY) or 0)
        gone = purged_share(self.conn, self.path)
        if gone is None:
            if self.purged_count:
                return 0  # (the counts kept of what was deleted cannot be read: nothing more is deleted to add to them)
            gone = ArchiveShare(self.path)
        upsert = "INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body"
        while True:
            page = self.conn.execute("SELECT rowid, slug, body FROM archive WHERE rowid > ? ORDER BY rowid LIMIT ?", (at, PURGE_PAGE)).fetchall()
            young, deleted, looked = False, [], set()
            for rowid, slug, body in page:
                try:
                    pair = json.loads(body)
                    old = int(pair.get("start_ms") or 0) < cutoff
                except (TypeError, ValueError, AttributeError):
                    pair, old = None, True  # (a body that is no record: left where it is, and passed by)
                if not old:
                    young = True  # (the first record not that old: the next pass goes on from it)
                    break
                at = rowid
                window = window_of(pair) if isinstance(pair, dict) else ""
                if not window or window in looked or self.windows.get(window):
                    continue  # (a working record of the window: kept)
                looked.add(window)
                try:
                    held = [(s, json.loads(b)) for s, b in self.conn.execute(
                        "SELECT slug, body FROM archive WHERE slug = ? OR (slug >= ? AND slug < ?) OR (slug >= ? AND slug < ?)",
                        (window, window + "#", window + "$", window + "@", window + "A"))]  # (the keys of a window's records: ArchiveShare.learn)
                    held = [(s, p) for s, p in held if window_of(p) == window]
                    probe = ArchiveShare()
                    for s, p in held:
                        probe.quote(s, p)
                    if not probe.plain or any(int(p.get("start_ms") or 0) >= cutoff for _, p in held):
                        continue  # a record of it that is no plain withdrawn quote: the window kept whole
                except (TypeError, ValueError, AttributeError, KeyError):
                    continue  # (a record of it that cannot be read: kept)
                for s, p in held:
                    gone.add(s, p)
                gone.count += len(held)
                gone.known.pop(window, None)  # (nothing of it is left to read: ShareWork counts the archive on top of these)
                deleted.extend(s for s, _ in held)
            if deleted:
                with self.conn:  # (the records gone and their counts kept together — or neither)
                    self.conn.executemany("DELETE FROM archive WHERE slug=?", ((s,) for s in deleted))
                    self.conn.execute(upsert, (PURGED_KEY, json.dumps(gone.state(0), ensure_ascii=False)))
                    self.conn.execute(upsert, (PURGED_N_KEY, str(self.purged_count + len(deleted))))
                    self.conn.execute(upsert, (PURGE_AT_KEY, json.dumps(at)))
                saved = at
                self.purged_count += len(deleted)
                done += len(deleted)
            if young or len(page) < PURGE_PAGE or time.perf_counter() - began >= budget_s:
                break
        if at != saved:
            self.kept(PURGE_AT_KEY, at)  # (records passed by and kept: not read again)
        if done:
            self.release_space()
        return done

    RELEASE_PAGES = 2048  # release_space: at most this many pages a pass (8 MB at SQLite's 4 KB)

    def release_space(self) -> int:
        """1.155.18 (the sixth outside audit, P2-16): the pages a purge freed handed back to the disk — RELEASE_PAGES at most a pass — where
        the file can (auto_vacuum INCREMENTAL: one made by 1.155.18 on); an older file reuses them for what it writes next. The pages
        released; never raises."""
        try:
            if self.conn.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
                return 0
            free = int(self.conn.execute("PRAGMA freelist_count").fetchone()[0])
            if free:
                self.conn.execute(f"PRAGMA incremental_vacuum({min(free, self.RELEASE_PAGES)})").fetchall()
            return min(free, self.RELEASE_PAGES)
        except sqlite3.Error:
            return 0

    def has_archive(self) -> bool:
        return self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive'").fetchone() is not None

    def archive_count(self) -> int:
        """How many records the archive holds (none in a file nothing was moved in yet)."""
        return int(self.conn.execute("SELECT COUNT(*) FROM archive").fetchone()[0]) if self.has_archive() else 0

    def archived(self) -> Iterator[dict]:
        """The archived records, one at a time and never kept: the review page counts them so (LiveBot.preopen_review) when
        it cannot go by their kept counts (ArchiveShare)."""
        if self.has_archive():
            for (body,) in self.conn.execute("SELECT body FROM archive"):
                yield json.loads(body)

    def close(self) -> None:
        with contextlib.suppress(sqlite3.Error):
            # 1.155.18 (the sixth outside audit, P2-16): the write-ahead log folded in and cut back at a clean close — left to grow to its
            # last peak until the next checkpoint (a start's first reads)
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        self.conn.close()

    async def empty(self) -> None:
        """1.155.55: the records in memory let go of — a ledger's that is closed, its controller gone (LiveBot.preopen_let_go) — a few at a
        time: at once they took a quarter of a second of the event loop, 70,000 of them. The file is not touched, nor the table as whoever
        is going through it has it."""
        rows, self.rows = list(self.rows.values()), {}
        self.reindex()
        while rows:
            del rows[-200:]
            await asyncio.sleep(0)

    def kept(self, name: str, value: Any = None) -> Any:
        """1.154.97: a value kept across starts in the settings table (as pause keeps its own): written when ``value`` is given; the
        one kept, None for none."""
        if value is not None:
            with self.conn:
                self.conn.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body", (name, json.dumps(value)))
        row = self.conn.execute("SELECT body FROM settings WHERE key=?", (name,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, name: str, value: Any) -> None:
        """kept's write of what the next start has to find (an operator's pause, a loss line's trip): owed until the file has taken it
        (1.155.43) — by this write, whose error goes on to its caller, or with the records' owed ones (catch_up)."""
        self.owed[name] = value
        self.kept(name, value)
        self.owed.pop(name, None)

    def pause(self, value: bool | None = None) -> bool:
        if value is not None:
            self.put("paused", value)
        row = self.conn.execute("SELECT body FROM settings WHERE key='paused'").fetchone()
        return bool(json.loads(row[0])) if row else False


class KeyLending:
    """The rule taker's own key (RULE_API_KEY), lent while that taker is idle (1.154.21, RULE_KEY_LEND). Predict limits each key
    by itself (240 requests a minute); 11-17 the bot's key and the pre-open mode's ran at their pace all day — a new window's
    orders 13 s behind its listing, the account snapshot 481 s a read, ninety 429s on the bot's key in 2.3 hours — while the
    rule taker's key, its own since 1.154.12, did nothing outside its hours (01:00–07:00 Beijing) and the makers' moments. So,
    outside those: the orderbook feed's reads go out on it (the bot's key left to the model trader) and the pre-open mode's
    requests overflow onto it. One policy for both (the bot's, LiveBot.key_lending):

    - never from LEND_BEFORE_MS before the rule taker next needs the key at speed (rules.RuleTaker.busy_in), nor while it does;
    - behind the rule taker's own requests there (the borrowers' are low: PredictPacer.LOW_RESERVE), at the key's pace as ever;
    - a refusal of a borrowed request by that key (a 429, a 401 / 403) pauses all borrowing for LEND_OFF_S, and a 429's
      cooldown is the rule taker's client's too (one key, one limit at Predict).

    Also what a borrowing client shares its cooldown with (safe_api's ``shared``: blocked_until)."""

    def __init__(self, owner: Any):
        self.owner = owner
        self.off_until, self.off_why = 0.0, ""  # after a refusal: nothing more on the key until then, and why

    def taker(self) -> Any:
        rules = getattr(self.owner, "rules", None)
        return rules if rules is not None and getattr(rules, "alive", True) else None

    def key(self) -> str:
        """The key, when it is one to lend at all: set, the rule taker's alone (not the bot's own), the lending on."""
        c = self.owner.config
        key = str(getattr(c, "rule_api_key", "") or "")
        others = {str(getattr(c, name, "") or "") for name in ("predict_api_key", "preopen_api_key", "predict_book_api_key")}
        others |= {str(extra or "") for extra in getattr(c, "preopen_api_keys", ()) or ()}  # (1.154.59: the pre-open mode's further keys)
        return key if key and getattr(c, "rule_key_lend", True) and key not in others else ""

    def busy_in(self) -> int | None:
        """ms until the rule taker needs the key at speed (0: now); None: not for any window it follows, or none runs."""
        taker = self.taker()
        return taker.busy_in(taker.now()) if taker is not None else None

    def why(self, spare_ms: int = 0) -> str:
        """Why the key is not lent now ("" when it is): none to lend, a refusal's pause, its cooldown, or the rule taker
        needing it within LEND_BEFORE_MS (and ``spare_ms`` more: a read that takes that long — the snapshot's)."""
        if not self.key():
            return "没有可借的 Key"
        if time.monotonic() < self.off_until:
            return f"{self.off_why}，{-(-int(self.off_until - time.monotonic()) // 60)} 分钟内不借"
        if self.blocked_until - time.monotonic() > 0:
            return "那把 Key 在限流冷却中"
        busy = self.busy_in()
        if busy is not None and busy <= LEND_BEFORE_MS + spare_ms:
            return "规则吃单正在用" if busy <= 0 else f"规则吃单 {-(-busy // 60_000)} 分钟后要用"
        return ""

    def off(self, why: str, seconds: float = LEND_OFF_S) -> None:
        self.off_until, self.off_why = time.monotonic() + seconds, why
        LOG.warning("暂停借用规则吃单的 Key %d 分钟：%s", int(seconds // 60), why)

    def refused(self, until: float, limited: bool = True) -> None:
        """The key answered a borrowed request with its limit (the orderbook feed's: PredictFeed.fetch): the rule taker's
        client pauses until ``until`` (monotonic) as it would on a 429 of its own, and the borrowing pauses. 1.155.18 (the
        sixth outside audit, P1-01): as the General answer it is — those are reads — so it holds no cancel of the taker's
        (live.PredictApi.cooling); it held them all for its twenty seconds."""
        self.note_bucket("general_until", until)
        self.blocked_until = until
        self.off("那把 Key 被限流（429）" if limited else "那把 Key 要求稍后再试")

    @property
    def blocked_until(self) -> float:
        taker = self.taker()
        return float(getattr(getattr(taker, "api", None), "blocked_until", 0.0) or 0.0) if taker is not None else 0.0

    @blocked_until.setter
    def blocked_until(self, value: float) -> None:
        api = getattr(self.taker(), "api", None)
        if api is not None and value > float(getattr(api, "blocked_until", 0.0) or 0.0):
            api.blocked_until = value

    def bucket_until(self, kind: str) -> float:
        """Which kind of answer began the rule taker's client's cooldown (1.155.18, P1-01: live.PredictApi.bucket_until)."""
        get = getattr(getattr(self.taker(), "api", None), "bucket_until", None)
        return float(get(kind) or 0.0) if callable(get) else 0.0

    def note_bucket(self, kind: str, until: float) -> None:
        if callable(note := getattr(getattr(self.taker(), "api", None), "note_bucket", None)):
            note(kind, until)


class Attempts:
    """The discovery's ``attempts`` (record key -> the attempt after its last record), answered from the ledger's index as it
    stands when asked (1.154.20) instead of a dict made by walking every record at each pass. A key's figure only changes
    when a record of that key is saved, and the discovery asks for a key it is about to queue — one with no placement under
    way — so what it reads is what the walk at the pass's start would have held."""

    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    def get(self, key: str, default: int = 0) -> int:
        return self.ledger.attempt_after(key, default)


class NotSent(core.RemoteError):
    """A local gate refused the request before its bytes were dispatched."""


def queue_rank(c: dict) -> int:
    """The placement queue's order (1.154.8): a window found at its listing first — 一有新的就挂、排在最前 (11-17: behind a backlog of
    557 listed windows, the new listings waited 57 minutes: the queue went by start alone, theirs the latest) — then the backlog, the
    soonest start first. An int, as the queue's entries always were (start, key, candidate). 1.154.21: among the windows of one
    start (a listing brings every card's next window at once), level by level — every card's first level, the bid nearest the
    market and the one whose place in the queue counts, before anyone's deeper ones: the key ordered them card by card, so
    the last card's first level went out behind six deeper levels of every card before it."""
    return int(c["start_ms"]) - (FRESH_FIRST_MS if c.get("fresh") else 0) + int(c.get("level") or 0)


def safe_api(base: str, key: str, wallet: Any, before_send: Any = None, shared: Any = None) -> Any:
    """A PredictApi for this mode: the bot's own request path, every answer checked for success, ``before_send`` judged
    right before an order's bytes go out, and the rate-limit cooldown shared with ``shared`` (the bot's own client): a 429
    on either pauses both."""
    import live

    class Api(live.PredictApi):
        # 1.155.50: 200,000 open orders a read at 100 a page. Past this many pages the list is never whole and nothing new is placed: the 60
        # of 1.131.2 — 3,000 orders at 50 — was passed at 11-07 01:20 by twenty cards, four levels, a day ahead; the 600 of 1.136.1 was
        # 60,000 at 100, and 12-18 stood at 506 pages. What such a list costs: 0.25 s of the event loop a snapshot at 100,000 orders,
        # 0.4 at 150,000 (0.12 at 50,000); told ahead from PAGES_NEAR of it (Controller.pages_watch)
        ORDERS_PAGES_MAX = 2000
        ORDERS_UNREAD = ("signature", "salt", "maker", "signer", "taker", "nonce", "feeRateBps", "signatureType")

        @property
        def blocked_until(self) -> float:
            own = self.__dict__.get("_blocked_until", 0.0)
            return max(own, getattr(shared, "blocked_until", 0.0)) if shared is not None else own

        @blocked_until.setter
        def blocked_until(self, value: float) -> None:
            self.__dict__["_blocked_until"] = value
            if shared is not None and value > getattr(shared, "blocked_until", 0.0):
                shared.blocked_until = value

        def bucket_until(self, kind: str) -> float:
            """Which kind of answer began the cooldown, shared as the cooldown is (1.155.18, the sixth outside audit, P1-01: a
            read's 429 on a sibling held this client's cancels, live.PredictApi.cooling knowing its own kinds alone)."""
            own, other = super().bucket_until(kind), getattr(shared, "bucket_until", None)
            return max(own, float(other(kind) or 0.0)) if callable(other) else own

        def note_bucket(self, kind: str, until: float) -> None:
            super().note_bucket(kind, until)
            if callable(note := getattr(shared, "note_bucket", None)):
                note(kind, until)

        async def send(self, method: str, path: str, payload: Any, timeout: int) -> bytes:
            if core.predict_tail(path) == "/orders" and method == "POST":
                # (1.155.44: live.ORDERS_SHUT here too — said by PredictApi.send, its refusal read as an answer gone missing: the order's
                # money and its window held until its end, though nothing had left)
                why = live.ORDERS_SHUT or (before_send(payload) if before_send is not None else "")
                if why:
                    raise NotSent(why)
            # the bot's own request path (its headers, its pooled connections: a plain request without them is refused with a 403
            # by Predict's edge); the pool resends a POST only when the request could not be sent at all on a connection the
            # server had closed — nothing of it taken — never after an answer went missing
            return await super().send(method, path, payload, timeout)

        async def call(self, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
            answer = await super().call(method, path, *args, **kwargs)
            if method == "POST" and core.predict_tail(path) == "/orders" and isinstance(answer, dict) and answer.get("success") is False:
                # 1.154.33 (an outside review, R17): Predict's refusal of an order in a 2xx answer, in its own words, is what the
                # bot's own client makes of it (live.PredictApi.create_order): OrderRejected, the same text — a definite refusal
                # to place_pair and to the rule taker (rules.RuleTaker.send) alike, its duplicate's wording ("already exists")
                # still an order that may exist. The plain error below, which has no status, made it "unknown" to both: its
                # money held and its hash looked up over and over until the order's end (here every two minutes until a quarter
                # hour past the window: a day of look-ups for a window quoted a day ahead), its outcome kept from the model
                # trader's positions check meanwhile
                code = str(answer.get("error") or "") if path.startswith("/v2/") and isinstance(answer.get("error"), str) else ""
                why = core.http_error_text(answer)  # (1.155.38: /v2 names the rule an order broke — its code beside its words, as create_predict_order)
                raise live.OrderRejected("下单被拒绝：" + (f"{code}：" if code and code not in why else "") + (why or "Predict 没有说明原因"))
            # an explicit success=false is a refusal, whatever the status; a dict without the key passes, as the bot's own
            # client takes it (1.127.1: POST /orders/remove answers {"success": true, "removed": [...], "noop": [...]} with
            # no "data" key — requiring one read every cancel as a failure, and the withdrawn pairs kept their money)
            if not isinstance(answer, dict) or answer.get("success", True) is not True:
                raise core.RemoteError(f"Predict 应答不是已确认成功的数据（{method} {path.split('?')[0]}），保留订单状态与额度")
            return answer

    return Api(base, key, wallet)


def protocol_problem(market: dict, settings: Settings) -> str:
    """Why a listed market of Predict's new protocol is not quoted ("" when it is, or is not on it): the switch off
    (PREOPEN_PREDICT_PROTOCOL, 1.155.38 — core.protocol_refusal's words, as from 1.155.36); on, a market whose price steps are
    coarser than the whole cent every level is quoted at."""
    if not core.protocol_refusal(market):
        return ""
    if not getattr(settings, "predict_protocol", False):
        return core.protocol_refusal(market)
    try:
        decimals = int(market.get("decimalPrecision") if market.get("decimalPrecision") is not None else 2)
    except (TypeError, ValueError):
        decimals = -1
    if not 2 <= decimals <= 16:
        return f"新协议市场的价位精度（decimalPrecision {market.get('decimalPrecision')!r}）不是整分以下，挂不了整分的价"
    return ""


def candidate_problem(market: dict, now_ms: int, config: Any, settings: Settings) -> str:
    """Why a listed market is not one of this mode's ("" when it is): only exact, listed slugs of the configured cards,
    starting within PREOPEN_AHEAD_MINUTES (any day) and not within PREOPEN's entry seconds, registered, visible, open or
    awaiting matching, with no maker fee, with an id, a condition and a question that agrees with the slug's time."""
    slug = str(market.get("categorySlug") or market.get("slug") or "")
    for rolling in core.preopen_cards():  # 1.142.0: the hourly and daily cards too, each reading its own slugs
        start = rolling.start_of(slug)
        if start is None:
            continue
        if rolling.key not in settings.markets:
            return "不在 PREOPEN_MARKETS 里"
        if why := protocol_problem(market, settings):  # 1.155.36: a round on Predict's new protocol — before every other reason (1.155.38: unless PREOPEN_PREDICT_PROTOCOL)
            return why
        if not weekend_ok(settings, rolling.key, start):  # 1.154.86: the listings the category answer brings, as window_starts
            return weekend_words(settings) + f"（{weekend_knob(settings)}）"  # (1.154.87: the cards picked)
        if off_hour(settings, start):  # 1.155.48
            return f"每天 {core.day_spans_text(settings.off_hours)} 开始的场次不挂（PREOPEN_OFF_HOURS，北京时间）"
        if not rolling.on_grid(start):
            return "链接里的时间不在场次边界上"
        timed = settings.timing(rolling.key)  # 1.152.0: BTC 5-minute's own entry cut-off and horizon
        if start - now_ms < timed.entry_cutoff * 1000:  # (1.155.13: or its signed expiry and Predict's two minutes, where further)
            return "已开始或不足 3 分钟" if timed.entry_cutoff == 180 else f"已开始或不足 {timed.entry_cutoff} 秒"
        if start - now_ms > timed.ahead_minutes * 60_000:
            return f"开始还在 {timed.ahead_minutes} 分钟之外（之后再扫）"
        holidays = config.holidays.get(rolling.exchange, frozenset()) if rolling.exchange else frozenset()
        if not rolling.exists(start, holidays):
            return "不在交易时段内"
        if shut := market_shut(rolling, start, settings):  # (1.155.14: the hours the settings keep a US stock card to)
            return shut
        if lean := leaning_window(rolling, start):
            return lean
        if str(market.get("status") or "").upper() != "REGISTERED" or market.get("isVisible") is False:
            return f"状态 {market.get('status') or '?'}" + ("、不可见" if market.get("isVisible") is False else "")
        if str(market.get("tradingStatus") or "").upper() not in {"OPEN", "MATCHING_NOT_ENABLED"}:
            return f"交易状态 {market.get('tradingStatus') or '缺失'}"
        if str(market.get("makerFeeBps") or "0") not in {"0", "0.0"}:
            return f"挂单费率 {market.get('makerFeeBps')} bps"
        if not market.get("id") or not market.get("conditionId"):
            return "缺少 id 或 conditionId"
        if rolling.title_problem(str(market.get("question") or market.get("title") or ""), start):
            return "问题里的时间段和链接对不上"
        return ""
    return "不是涨跌卡（15 分钟、5 分钟、小时、日）的链接"


def candidate(market: dict, now_ms: int, config: Any, settings: Settings) -> dict | None:
    """The pair to place for a listed market (candidate_problem says why not), or None."""
    if candidate_problem(market, now_ms, config, settings):
        return None
    slug = str(market.get("categorySlug") or market.get("slug") or "")
    rolling, start = next((r, s) for r in core.preopen_cards() if (s := r.start_of(slug)) is not None)
    spec = rolling.window_spec(start)
    timed = settings.timing(rolling.key, start)  # 1.152.0: BTC 5-minute's own cancel time and signed expiry (1.155.40: a US card's pre-market one)
    return {"slug": slug, "key": rolling.key, "market_id": str(market["id"]), "start_ms": start, "end_ms": rolling.end_of(start),  # 1.142.0: settled after the end
            "cancel_ms": start - timed.cancel_seconds * 1000, "expires": start // 1000 - timed.expiry_seconds,
            "day": dt.datetime.fromtimestamp(start / 1000, core.BEIJING).date().isoformat(), "name": spec.name}


OPEN_FIRST_MINUTES = core.OPEN_FIRST_MINUTES  # 1.151.1: the first window after any open or reopen is never quoted — PREOPEN_OPEN_QUIET_MINUTES lengthens it, never takes it away


def open_quiet_ms(settings: Any) -> int:
    """How long after an open or a reopen no window starting then is quoted (session_opening's ``quiet_ms``): the setting
    (PREOPEN_OPEN_QUIET_MINUTES), at least OPEN_FIRST_MINUTES — the first window after a reopen is the one whose direction
    is out before it starts (11-16: gold's 18:00–18:15 ET swept hours ahead; Polymarket lists no window there at all), so
    0 on the control page no longer quotes it (1.151.1; it did from 1.135.1)."""
    return max(int(getattr(settings, "open_quiet_minutes", 0) or 0), OPEN_FIRST_MINUTES) * 60_000


def card_hours(rolling: Any, settings: Any = None) -> str:
    """The shut stretches a card's windows keep out of in this mode (core.market_shuts): its own ``hours`` — but a US stock card's
    ("us", the regular session) are Predict's 23 hours ("us23": core.us23_session) under PREOPEN_US_HOURS=23h, the default
    (1.155.14 (美股 23 小时)). No ``settings``: the card's own, as the model trader keeps them (core.window_hours_hold)."""
    hours = getattr(rolling, "hours", "")
    # (1.155.40: any part of the 23 hours beside the regular session — us_session_off keeps the windows to the parts chosen)
    if hours == "us" and settings is not None and getattr(settings, "us_hours", core.PREOPEN_US_HOURS_DEFAULT) != "regular":
        return "us23"
    return hours


def session_opening(rolling: Any, start_ms: int, holidays: frozenset, quiet_ms: int, settings: Any = None) -> bool:
    """Whether a stock card's window starts within ``quiet_ms`` of one of its exchange's session segments' open (the day's
    open, the afternoon's): the opening auction's indicative price and the break's news are public before the index moves,
    so that window's direction is no coin toss (1.135.1: not quoted, PREOPEN_OPEN_QUIET_MINUTES). A card with ``hours``
    within ``quiet_ms`` of the end of one of its shut stretches likewise — gold's and oil's reopen at 18:00 New York time
    (1.150.1: 11-16's 18:00–18:15 ET window had its Up side swept hours ahead), a US stock's 09:30 open (1.151.0): what
    happened while shut is out before the index moves. 1.155.14 (美股 23 小时): the hours ``settings`` keep the card to (card_hours) —
    a US stock's reopen at 21:00 New York time under PREOPEN_US_HOURS=23h: each evening's, Sunday's, the one after a holiday."""
    if quiet_ms <= 0:
        return False
    if hours := card_hours(rolling, settings):
        return core.reopened_within(hours, start_ms, quiet_ms)
    if not rolling.exchange:
        return False
    tz = dt.timezone(dt.timedelta(hours=core.STOCK_MARKETS[rolling.exchange].utc_offset))
    day = dt.datetime.fromtimestamp(start_ms / 1000, tz).date()
    return any(seg_open <= start_ms < seg_open + quiet_ms for seg_open, _ in core.session_segments(rolling.exchange, day, holidays))


SHUT_TEXT = core.SHUT_TEXT  # the shut stretches, in words (1.150.1, 1.151.0; 1.155.14: us23)


def us_auction(start_ms: int) -> str:
    """1.155.14 (美股 23 小时): the regular session's auction a US stock card's window starting at ``start_ms`` begins with, as the
    reason it is not quoted over Predict's 23 hours ("" for none): the one starting at the open (09:30 New York time, us_session)
    or at the close (16:00; a half day's 13:00 is where Predict's hours end anyway — market_shut says that first). The opening
    and the closing cross print at that instant and the index moves with them, and the exchanges publish the auction's
    imbalance before the window starts, while this mode's bids rest until seconds before it. (Under PREOPEN_US_HOURS=regular
    the 09:30 one is the reopen's first, session_opening, and the 16:00 one in the shut.) Looked up by the UTC day
    (core.us_auction_starts, cached): the discovery asks it of every window."""
    if start_ms not in core.us_auction_starts(core.UNIX_ORDINAL + start_ms // core.DAY_MS):
        return ""
    session = core.us_session(core.et_date(start_ms))
    return (f"{'开盘' if session and start_ms == session[0] else '收盘'}竞价那一场（纽约 {core.et_clock(start_ms):%H:%M} 开始）不挂："
            "竞价在开场那一刻成交、指数跟着跳，买卖失衡开场前就公开了")


def market_shut(rolling: Any, start_ms: int, settings: Any = None) -> str:
    """Why a window of a card with ``hours`` is not quoted ("" when it may be): it starts in or runs into one of the card's
    shut stretches (core.market_shuts). Gold's and oil's index stands still while CME is shut, and Predict lists those
    windows all the same: 11-16 each of 17:00–18:00 ET had the mode's Down bids filled hours before it began, the Up ones
    left (1.150.1); a CME holiday's early halt likewise, and a US stock's index outside the regular session (1.151.0).
    1.155.14 (美股 23 小时): the hours ``settings`` keep the card to (card_hours) — a US stock's outside Predict's 23 hours under
    PREOPEN_US_HOURS=23h, and there its regular session's two auction windows too (us_auction). The candidate check, the
    discovery (window_starts) and the check of what rests at a start (Controller.differs) all ask here."""
    hours = card_hours(rolling, settings)
    if hours and core.market_shuts(hours, start_ms, rolling.end_of(start_ms)):
        return f"{rolling.coin}休市（{SHUT_TEXT[hours]}）"
    if hours == "us23" and (auction := us_auction(start_ms)):
        return f"{rolling.coin}{auction}"
    if hours == "us23" and (off := us_session_off(start_ms, settings)):
        return f"{rolling.coin}{off}"
    return ""


def us_session_off(start_ms: int, settings: Any) -> str:
    """1.155.40: why a US stock card's window over Predict's 23 hours is not quoted for its part of them ("" when it is): PREOPEN_US_HOURS
    names the parts quoted (core.us_session_of — the night, the pre-market, the regular session, the after-hours), and this one's is
    not among them."""
    part = core.us_session_of(start_ms)
    if part in getattr(settings, "us_sessions", core.us_sessions_of(getattr(settings, "us_hours", core.PREOPEN_US_HOURS_DEFAULT))):
        return ""
    return f"{core.US_SESSION_NAMES[part]}（纽约 {core.US_SESSION_SPANS[part]}）的场次不挂（控制台“美股卡挂哪些时段”没选{core.US_SESSION_NAMES[part]}）"


def us_hours_words(settings: Any, quiet: int) -> str:
    """1.155.14 (美股 23 小时): the hours the US stock cards are quoted in (PREOPEN_US_HOURS), as the status says them after the cards'
    names; ``quiet``: the minutes after a reopen in force (open_quiet_ms)."""
    hours = getattr(settings, "us_hours", core.PREOPEN_US_HOURS_DEFAULT)
    pre = int(getattr(settings, "us_pre_cancel_seconds", 0) or 0)
    # (1.155.40: the pre-market's own cancel time, where it is quoted)
    pre_words = f"；盘前（纽约 04:00–09:30）开始的场次开场前 {pre} 秒撤单" if pre and hours != "regular" and "pre" in core.us_sessions_of(hours) else ""
    if hours == "23h":
        return (f"挂 Predict 开的 23 小时（纽约时间 21:00 到次日 20:00，半日市到 13:00；每天 20:00–21:00、周末、美国假日不挂），"
                f"重开后头 {quiet} 分钟、09:30 开盘和 16:00 收盘那一场不挂" + pre_words)
    if hours == "regular":
        return f"只挂美股常规交易时段内的场次（纽约时间 09:30–16:00，美国假日、半日市按日历），开盘后头 {quiet} 分钟的不挂"
    parts = core.us_sessions_of(hours)  # 1.155.40: some parts of the 23 hours
    named = lambda keys: "、".join(f"{core.US_SESSION_NAMES[k]}（{core.US_SESSION_SPANS[k]}）" for k in keys)
    return (f"只挂 Predict 23 小时里的{named(k for k in core.US_SESSION_KEYS if k in parts)}，"
            f"不挂{'、'.join(core.US_SESSION_NAMES[k] for k in core.US_SESSION_KEYS if k not in parts)}（纽约时间；控制台“美股卡挂哪些时段”）"
            + ("，09:30 开盘那一场不挂" if "regular" in parts else "") + ("，16:00 收盘那一场不挂" if "post" in parts else "")
            + (f"，重开后头 {quiet} 分钟不挂" if "night" in parts else "") + pre_words)


# 1.154.19 — a window whose outcome is known to lean is not one to bid on both sides of. The rule taker's windows this mode leaves
# out, by card (rules.RULES): gold's 05:15 New York quarter hour, Monday to Friday — Down 65% over a year (London's morning fix
# ahead); 11-18 the mode's Up bids there were sold into down the whole ladder, 190 shares at 42.4¢ on average, hours before the
# window, the Down bids left alone. (The shut quarter hours and the reopen's first, the taker's other windows on by default, are
# left out already: market_shut, session_opening.) 1.154.33 (an outside review, CR-05): and the slot scan's other three (1.153.2:
# leaning the same way in both halves of the year) — gold's 05:00 (Up 62%) and 16:45 (Up 60%), oil's 00:45 (Down 62%). The
# rule taker has them off by default, but the lean is the window's, whoever trades it: both sides bid there, the losing one is
# sold to it first. With one of them on in the rule taker, this mode's bid on the other side also held the taker's limit under it
# (the self-trade guard: rules.RuleTaker.own_asks)
LEANING_RULES = {"XAU-15M": ("gold_0515", "gold_0500", "gold_1645"), "CL-15M": ("oil_0045",)}


def rules_of(key: str) -> Any:
    import rules
    return rules.RULE_OF[key]


def leaning_window(rolling: Any, start_ms: int) -> str:
    """Why a window is not quoted ("" when it may be): it is one of the rule taker's windows on this card that this mode leaves out
    (LEANING_RULES) — in New York time, as the rule is: 18:15 Beijing in winter, 17:15 in summer."""
    keys = LEANING_RULES.get(getattr(rolling, "key", ""), ())
    if not keys:
        return ""
    import rules
    for key in keys:
        rule = rules.RULE_OF[key]
        if rule.matches(start_ms):
            return f"{rule.name} 这一场不挂：结果有偏向（回测{rule.word}占多数），两边都挂只会被吃掉输的那边"
    return ""


WEEKEND_END_HOUR = 8  # the weekend runs to Monday this o'clock Beijing (1.139.2: Sunday evening in the US to the Asian open is crypto's thinnest stretch)


def on_weekend(ms: int) -> bool:
    """Whether the moment falls in the weekend — Saturday 00:00 to Monday WEEKEND_END_HOUR, Beijing time (PREOPEN_WEEKEND=off: no
    window starting then is quoted, 1.136.0; 1.139.2: to Monday 08:00, was Monday 00:00)."""
    at = dt.datetime.fromtimestamp(ms / 1000, core.BEIJING)
    return at.weekday() >= 5 or (at.weekday() == 0 and at.hour < WEEKEND_END_HOUR)


def weekend_ok(settings: Any, key: str, start_ms: int) -> bool:
    """Whether a card's window starting at ``start_ms`` may be quoted under PREOPEN_WEEKEND: any on a weekday; on the weekend
    (on_weekend) none when it is off, and with it btc (1.154.86, the owner: \"加个周末可以只挂BTC的选项\") only the cards of
    ``weekend_only`` — BTC's 15-minute, 5-minute, hourly and daily, those PREOPEN_MARKETS has on."""
    if not on_weekend(start_ms):
        return True
    if not getattr(settings, "weekend", True):
        return False
    only = getattr(settings, "weekend_only", frozenset())
    return not only or key in only


def off_hour(settings: Any, start_ms: int) -> bool:
    """1.155.48 (the owner, 12-24: "预挂指定时间段关闭的"): whether a window starting at ``start_ms`` falls in the hours of the Beijing day that are
    not quoted (PREOPEN_OFF_HOURS) — any card's, by its start alone: the spans' beginning in, their end out."""
    return core.in_day_spans(getattr(settings, "off_hours", ()), start_ms)


def weekend_cards(settings: Any) -> list[str] | None:
    """The cards quoted on the weekend by name (core.tally_name: BTC 15分, BTC 5分…), those PREOPEN_MARKETS has on, in the control
    page's order — None when the weekend holds no card back (1.154.87)."""
    only = getattr(settings, "weekend_only", frozenset())
    if getattr(settings, "weekend", True) and not only:
        return None
    on = getattr(settings, "markets", frozenset())
    return [core.tally_name(c) for c in core.preopen_cards() if c.key in only and c.key in on] if getattr(settings, "weekend", True) else []


def weekend_words(settings: Any) -> str:
    """PREOPEN_WEEKEND / PREOPEN_WEEKEND_MARKETS in words where they hold anything back (\"\" when the weekend is quoted as any
    day): 周末不挂; 周末只挂 BTC (btc, nothing picked); 1.154.87 the cards picked — 周末只挂 BTC 15分、BTC 5分, or none of them lit."""
    if not getattr(settings, "weekend", True):
        return "周末不挂"
    if not getattr(settings, "weekend_only", frozenset()):
        return ""
    if getattr(settings, "weekend_pick", None) is None:
        return "周末只挂 BTC"
    names = weekend_cards(settings)
    return "周末只挂 " + "、".join(names) if names else "周末一张都不挂（“周末挂哪几张卡”点亮的卡都没在“预挂哪几张卡”里点亮）"


def weekend_knob(settings: Any) -> str:
    """The setting that holds a weekend window back (1.154.87): PREOPEN_WEEKEND_MARKETS when cards are picked and the weekend is not
    switched off, else PREOPEN_WEEKEND."""
    return "PREOPEN_WEEKEND_MARKETS" if getattr(settings, "weekend_pick", None) is not None and getattr(settings, "weekend_mode", "on") != "off" else "PREOPEN_WEEKEND"


def window_starts(now_ms: int, config: Any, settings: Settings, kept: dict | None = None) -> list[tuple[Any, int]]:
    """The windows this mode looks for now: each configured card's quarter hours from PREOPEN_ENTRY_SECONDS ahead to
    PREOPEN_AHEAD_MINUTES ahead, whatever the day, on the card's exchange session, a stock card's first windows after each
    session open left out (session_opening), gold's and oil's in CME's shut too (market_shut), the weekend's when
    PREOPEN_WEEKEND is off — (card, start_ms), soonest first. 1.155.14 (美股 23 小时): a US stock card's over the hours
    PREOPEN_US_HOURS says (card_hours), its two auction windows left out under 23h (market_shut).

    1.155.41: ``kept`` — a dict the caller keeps for this function (Controller.windows_kept): each window's verdict stays in it
    for as long as the settings and the holiday table are the objects they were (both are replaced, never changed: the
    settings are frozen, the table is made once a Config). The five tests ask the card, the start, the settings and the
    calendar — none the clock: from one call to the next only the range moves, by a window a card every cycle. Worked out
    from nothing at every discovery pass they took 35–52 ms of the event loop for a day of 29 cards (2,500 windows) — every
    two seconds, twice a second around a listing, each time in one piece ahead of whatever else was due then: a window's
    cancel at its time, the rule taker's order. The same list, element for element (the tests work both out at every call:
    core.TRADE_AUDIT)."""
    out = []
    quiet_ms = open_quiet_ms(settings)
    ok: dict | None = None
    if kept is not None:
        if kept.get("settings") is not settings or kept.get("holidays") is not config.holidays:
            kept.clear()
            kept.update(settings=settings, holidays=config.holidays, ok={})
        ok = kept["ok"]
    walked = 0
    for rolling in core.preopen_cards():
        if rolling.key not in settings.markets:
            continue
        holidays = config.holidays.get(rolling.exchange, frozenset()) if rolling.exchange else frozenset()
        timed = settings.timing(rolling.key)  # 1.152.0: BTC 5-minute's own entry cut-off and horizon
        start = rolling.first_start(now_ms + timed.entry_cutoff * 1000)
        while start <= now_ms + timed.ahead_minutes * 60_000:
            walked += 1
            good = ok.get((rolling.key, start)) if ok is not None else None
            if good is None:
                good = bool(rolling.exists(start, holidays) and not market_shut(rolling, start, settings)
                            and not session_opening(rolling, start, holidays, quiet_ms, settings)
                            and not leaning_window(rolling, start) and weekend_ok(settings, rolling.key, start)  # (1.154.86: btc)
                            and not off_hour(settings, start))  # (1.155.48)
                if ok is not None:
                    ok[(rolling.key, start)] = good
            if good:
                out.append((rolling, start))
            start = rolling.next_start(start)  # a quarter hour, five minutes, an hour, a day (noon ET to noon ET: 23 or 25 hours over a switch)
    out.sort(key=lambda rs: (rs[1], rs[0].key))
    if ok is not None:
        if len(ok) > 2 * walked + WINDOWS_KEPT_SLACK:  # the windows gone by let go (a day adds some 2,900 at that size)
            for key in [key for key in ok if key[1] < now_ms]:
                del ok[key]
        if core.TRADE_AUDIT:
            plain = window_starts(now_ms, config, settings)
            core.trade_audit("preopen_windows", out == plain, f"{len(out)} kept / {len(plain)} worked out")
    return out


WINDOWS_KEPT_SLACK = 5000  # window_starts' kept verdicts: those of windows gone by are dropped once they outnumber twice the range's by this many


def window_slug(rolling: Any, start_ms: int) -> str:
    return rolling.slug_of(start_ms)


def settle_from(pair: dict) -> int:
    """When a pair's window is over and its result may be read: its end (1.142.0: an hour or a day after the start for the
    hourly and daily cards); a record from before kept no end — a quarter hour after its start, as then."""
    return int(pair.get("end_ms") or 0) or int(pair["start_ms"]) + 15 * 60_000


def waiting_settle(pair: dict) -> bool:
    """Whether a pair waits on Predict alone to settle its market: settle_pair found the market not settled (settle_wait) and
    every order of it is verified — its final record read, or never placed. 1.154.82 (an outside audit, 11-28): the wait is
    noted at the market's read, before any order is read, and a side in doubt (an order of unknown state, a final read that
    keeps failing) was taken for one waiting on Predict: no 仍未结清 notice for six hours past the end where it had half an
    hour, listed under 等 Predict 结算 as 两边已读完."""
    return bool(pair.get("settle_wait")) and all(order_verified(o) for o in (pair.get("orders") or {}).values())


def settle_wait_text(pair: dict, now_ms: int) -> str:
    """A pair waiting on Predict's settlement (settle_pair's settle_wait) in a few words: the market's status, the result Predict
    named if any, how long past the window's end (1.154.81)."""
    wait = pair.get("settle_wait") or {}
    minutes = max(0, (now_ms - settle_from(pair)) // 60_000)
    named = f"已写结果 {wait['result']}，" if wait.get("result") else "还没写结果，"
    return (f"{pair.get('name') or pair.get('slug')}（{named}市场状态 {wait.get('status') or '没说'}，结束后已 "
            + (f"{minutes // 60} 小时 {minutes % 60} 分" if minutes >= 60 else f"{minutes} 分钟") + "）")


def hms(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, core.BEIJING).strftime("%H:%M:%S")


def day_hms(ms: int, now_ms: int) -> str:
    """HH:MM:SS (Beijing), with the date when it is not today's (1.155.51: a daily card's next listing read as today's)."""
    return other_day(ms, now_ms) + hms(ms)


def other_day(ms: int, now_ms: int) -> str:
    """"12-24 " when ``ms`` is of another Beijing day than ``now_ms``; "" when it is of the same."""
    at = dt.datetime.fromtimestamp(ms / 1000, core.BEIJING)
    return "" if at.date() == dt.datetime.fromtimestamp(now_ms / 1000, core.BEIJING).date() else at.strftime("%m-%d ")


def usd_short(x: float) -> str:
    """An amount as a loss line is typed (1.155.12): $105, $105.37, $1,000 — no ".00"."""
    text = f"{x:,.2f}"
    return "$" + (text[:-3] if text.endswith(".00") else text)


def day_end_ms(day: str) -> int:
    """1.155.24: the end of a Beijing day ("2026-12-15") in ms — the next day's 00:00 there; 0 for what is no date."""
    try:
        date = dt.date.fromisoformat(day)
    except ValueError:
        return 0
    return int(dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), core.BEIJING).timestamp() * 1000)


def card_name(key: str) -> str:
    """1.155.24: a card as the control page names it (core.preopen_own_table: BTC-5M is "BTC 5 分钟"); its key for one not there."""
    return next((name for k, _, name, _ in core.preopen_own_table() if k == key), key)


def half_shares(price: Any, shares: Any) -> D:
    """1.155.54: half a level's shares — whole ones, and never so few that a side is under Predict's smallest order (a level already that small
    stays as it is)."""
    price, shares = D(str(price)), D(str(shares))
    least = (D(str(core.PREOPEN_MIN_SIDE_USD)) / price).to_integral_value(ROUND_CEILING) if price > 0 else shares
    return min(shares, max(shares // 2, least))


def half_ladder(ladder: Mapping[int, tuple], stay: Iterable[tuple[D, D]] | None = None) -> dict[int, tuple[D, D]]:
    """1.155.54 (the owner, 12-30: "我宁愿把每次的仓位降低一半，长期持续运行，也不愿意每天因为亏损达到某个金额就停止交易"): what a round keeps of
    its levels, {level: (price, shares)}, once its card goes on with half its size (Controller.card_half). Whole levels are left out — what
    stays was never touched and keeps its place in the queue: from the first level down, one is kept when the shares kept are then as near
    half of all so far as without it (a tie keeps it: the first level always), so of levels alike every second one stays. Where that leaves
    no half — a single level, one far larger than the rest: under a third or over two thirds of the shares kept, give or take a point (levels
    that double, 10, 20, 40, 80, 160, keep 67.7%) — every level at half its shares (half_shares): withdrawn and quoted again, at the end of
    the queue.

    ``stay``: what was kept as the card went on half (none: every level at half its shares), for its ladder changed since. The half stays of
    that kind, and those levels, where they are in the ladder still, are the half as long as they make one: a level put in, taken out or
    changed moves none of the others. Where they do not, others join them from the first down, while that brings it nearer; and where
    that does not either, the half is worked out anew."""
    levels = {int(i): (D(str(price)), D(str(shares))) for i, (price, shares) in sorted(ladder.items())}
    total = sum((shares for _, shares in levels.values()), D(0))
    near = lambda kept: 32 * total <= 100 * kept <= 68 * total
    if stay is not None and (stay := set(stay)) and (out := {i: level for i, level in levels.items() if level in stay}):
        kept = sum((shares for _, shares in out.values()), D(0))
        if not near(kept):
            for i, (price, shares) in levels.items():
                if i not in out and abs(2 * (kept + shares) - total) < abs(2 * kept - total):
                    out[i] = (price, shares)
                    kept += shares
        if near(kept):
            return dict(sorted(out.items()))
    kept = so_far = D(0)
    out = {}
    for i, (price, shares) in levels.items():
        so_far += shares
        if 2 * kept + shares <= so_far:
            out[i] = (price, shares)
            kept += shares
    if near(kept) and stay != set():
        return out
    return {i: (price, half_shares(price, shares)) for i, (price, shares) in levels.items()}


def whole_quote(pair: dict) -> tuple[float, float]:
    """1.155.54: a pair's price and its level's whole shares: its own (pair_quote), or for one quoted while its card was on half its size those
    of its level (``half``: Controller.enqueue)."""
    price, shares = pair_quote(pair)
    return price, float(pair.get("half") or shares)


def level_said(pair: dict) -> str:
    """Which of its round's levels a pair is, after the round's name: " 第 3 档", nothing for the first. 1.155.56: by its price once it has
    stepped aside (relevel) — its place is another level's."""
    if "@" in str(pair.get("slug") or ""):
        return f" {pair_quote(pair)[0] * 100:g}¢ 那一档"
    return f" 第 {int(pair['level']) + 1} 档" if pair.get("level") else ""


def ladder_words(ladder: Mapping[int, tuple]) -> str:
    """1.155.54: levels as a notice says them — 49¢×30、47¢×120."""
    return "、".join(f"{float(price) * 100:g}¢×{float(shares):g}" for _, (price, shares) in sorted(ladder.items()))


def when(ms: int, now_ms: int) -> str:
    """HH:MM (Beijing), with the date when it is not today's."""
    at, today = dt.datetime.fromtimestamp(ms / 1000, core.BEIJING), dt.datetime.fromtimestamp(now_ms / 1000, core.BEIJING).date()
    return at.strftime("%H:%M") if at.date() == today else at.strftime("%m-%d %H:%M")


def category_node(answer: Any) -> dict | None:
    """The market object inside a category answer, as the API sent it (the first with an id, a condition and outcomes);
    None when the answer carries none."""
    def walk(node: Any, depth: int = 0) -> dict | None:
        if depth > 8:
            return None
        if isinstance(node, dict):
            if node.get("id") is not None and "conditionId" in node and isinstance(node.get("outcomes"), list):
                return node
            for value in node.values():
                hit = walk(value, depth + 1)
                if hit is not None:
                    return hit
        elif isinstance(node, list):
            for value in node:
                hit = walk(value, depth + 1)
                if hit is not None:
                    return hit
        return None
    return walk(answer)


def listing_complete(node: dict) -> bool:
    """Whether a category's market object carries everything an order needs (LISTING_FULL_FIELDS, two outcomes with their
    tokens): placed on as it is, the details not read (1.133.0: one round trip less at a listing)."""
    outcomes = node.get("outcomes")
    return (all(k in node for k in LISTING_FULL_FIELDS) and isinstance(outcomes, list) and len(outcomes) >= 2
            and all(isinstance(o, dict) and o.get("onChainId") and o.get("indexSet") is not None for o in outcomes))


async def category_market(api: Any, slug: str) -> dict | None:
    """A window's market, by its category (GET /categories/<slug>: the read the bot's feed has always used for these
    markets), and then its details (GET /markets/<id>) unless the category's own market object carries every field the
    order needs (listing_complete); the slug put on it, ``_from`` saying which; None when the category is not listed (404).
    1.125.1: the market listing (/markets?marketVariant=…) answers 403 where the bot runs.
    1.155.18 (sixth outside audit P3-14): an answer under HTTP 200 that is no category's record at all (an error in an envelope,
    null, a list — core.category_record, as the feed reads it) is a read that failed, not "not listed": it read as None, and a
    window known listed was then put aside for a minute ("已发布的场次读不到"), one not yet listed counted a miss."""
    try:
        answer = await api.call("GET", f"/categories/{core.path_seg(slug)}")
    except core.RemoteError as error:
        if "HTTP 404" in str(error):
            return None
        raise
    found = core.predict_markets(answer)
    if not found:
        if not core.category_record(answer):
            raise core.RemoteError("Predict 的类别应答里没有类别记录")
        return None
    # 1.155.36: which protocol the category's markets trade on (a market's own record does not say), kept by slug: a round on
    # Predict's new protocol is no candidate (candidate_problem), nor the rule-taker's (rules.py) — core.protocol_of by categorySlug
    core.note_protocol(slug, answer)
    node = category_node(answer)
    if node is not None and str(node.get("id")) == found[0]["id"] and listing_complete(node):
        return {**node, "categorySlug": slug, "id": str(node["id"]), "_from": "category"}
    market = await api.market(found[0]["id"])
    return {**market, "categorySlug": slug, "id": market.get("id") or found[0]["id"], "_from": "details"}


def key_digest(key: str) -> str:
    """An API key's name in what is kept on disk (the ledger's writes_taken, 1.154.97): never the key itself."""
    return hashlib.sha256(key.encode()).hexdigest()[:16] if key else ""


def created_ms(market: Any) -> int:
    """1.154.90: Predict's own creation time of a market (its createdAt, ISO 8601; one without a zone read as UTC) in ms; 0 when
    the market object carries none (a category answer may not)."""
    text = str(market.get("createdAt") or "") if isinstance(market, dict) else ""
    if not text:
        return 0
    try:
        at = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return int((at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)).timestamp() * 1000)


def book_bids(answer: Any, priced: bool) -> list[tuple[D, D]]:
    """1.154.90: one side's bids on an order book answer (GET /markets/<id>/orderbook: [[price, size], …] — sizes summed by price,
    for the outcome the book prices, the first by indexSet: main.market_details), every level: that outcome's own bids
    (``priced``), else the other outcome's — a bid for it shows on the book as an ask at 1 − its price (main.flip_book). Not cut
    at PREDICT_DEPTH (predict_levels): a deeper level of ours may stand below twenty others."""
    data = answer.get("data", answer) if isinstance(answer, dict) else {}
    rows = data.get("bids" if priced else "asks") if isinstance(data, dict) else None
    out = []
    for row in rows if isinstance(rows, list) else []:
        try:
            price, size = (row[0], row[1]) if isinstance(row, (list, tuple)) else (row.get("price"), row.get("size", row.get("quantity")))
            price, size = D(str(price)), D(str(size))
        except (IndexError, TypeError, AttributeError, ValueError, ArithmeticError):
            continue
        if price.is_finite() and size.is_finite() and 0 < price < 1 and size > 0:
            out.append((price if priced else D(1) - price, size))
    return out


QUEUE_RESTING = ("open", "placing", "unknown")  # an order's states in which it may stand on the book (queue_figures: our own there)
QUEUE_UNSIDED = "涨跌两边的结果编号认不出，盘口分不清哪边"  # (queue_figures had no figures: the record's queue says so)


def queue_figures(answer: Any, pairs: list[dict]) -> dict[str, dict]:
    """1.154.90: what stood ahead of each of one window's records resting when its book was read (``pairs``), a side at a time:
    ``same`` — the shares bid at the record's price besides its own: at most this many were before it in that price's queue (any
    that came in the moment between our placement and the read are in it too); ``better`` — the shares bid above its price
    besides our own higher levels there: they fill first whatever the time; ``best`` — the side's best bid. A book
    showing less at the price than the record rests there was read before its order came onto it: everything there was before
    it (``early``). Record slug -> {"up": …, "down": …}; {} when the sides' outcomes cannot be told apart."""
    if not pairs:
        return {}
    orders = pairs[0].get("orders") or {}
    up_ix, down_ix = (int((orders.get(side) or {}).get("index_set") or 0) for side in ("up", "down"))
    if not up_ix or not down_ix or up_ix == down_ix:
        return {}
    priced = "up" if up_ix < down_ix else "down"
    book = {side: book_bids(answer, side == priced) for side in ("up", "down")}

    def resting(p: dict, side: str) -> D:
        order = (p.get("orders") or {}).get(side) or {}
        if order.get("state") not in QUEUE_RESTING:
            return D(0)
        return max(D(0), D(str(pair_quote(p)[1])) - D(str(order.get("filled") or 0)))
    out = {}
    for p in pairs:
        price = D(str(p.get("price") or pair_quote(p)[0]))
        figures = {}
        for side in ("up", "down"):
            levels = book[side]
            there = sum((q for px, q in levels if px == price), D(0))
            above = sum((q for px, q in levels if px > price), D(0))
            mine = resting(p, side)
            ours_above = sum((resting(o, side) for o in pairs if o is not p and D(str(o.get("price") or pair_quote(o)[0])) > price), D(0))
            early = there < mine
            figures[side] = {"same": float(there if early else there - mine), "better": float(max(D(0), above - ours_above)),
                             "best": float(max(px for px, _ in levels)) if levels else None, **({"early": True} if early else {})}
        out[p["slug"]] = figures
    return out


def fresh_windows(rows: Iterable[dict]) -> list[list[dict]]:
    """1.154.90: the windows found at their listing and placed (fresh records), each window's records together, its first level
    first — the latest placed window first."""
    by: dict[str, list[dict]] = {}
    for p in rows:
        if p.get("fresh") and int(p.get("placed_ms") or 0):
            by.setdefault(window_of(p), []).append(p)
    out = [sorted(ps, key=lambda p: (int(p.get("level") or 0), int(p.get("attempt") or 0))) for ps in by.values()]
    return sorted(out, key=lambda ps: -min(int(p["placed_ms"]) for p in ps))


def upper_mid(values: list[float]) -> float:
    """The middle of ``values`` as the status reads its medians (the upper one of an even count)."""
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def span_words(seconds: float) -> str:
    """23 小时 58 分 35 秒; 4 分 5 秒; 12.3 秒."""
    if seconds < 60:
        return f"{seconds:.1f} 秒"
    whole = int(round(seconds))
    h, m, s = whole // 3600, whole % 3600 // 60, whole % 60
    return (f"{h} 小时 " if h else "") + (f"{m} 分" if m or h else "") + (f" {s} 秒" if s else "")


def card_words(key: str) -> str:
    """A card's name for the queue's report: BTC 5分, ETH 15分, BTC 小时."""
    card = core.tally_card(key)
    return core.tally_name(card) if card is not None else key


def cycle_words(ms: int) -> str:
    """How often a card's windows come: 每 5 分钟, 每 15 分钟, 每小时, 每天."""
    return {3_600_000: "每小时", core.DAY_MS: "每天"}.get(ms, f"每 {ms // 60_000} 分钟")


def cadence_text(wins: list[list[dict]]) -> str:
    """/preopen 排队's 发布节奏: each card's fresh windows one after the other (starts a cycle apart) — how long between the reads
    that found them listed, and how long before its start a window was found listed."""
    per: dict[str, list[dict]] = {}
    for ps in wins:
        if ps[0].get("seen_ms") and ps[0].get("key"):
            per.setdefault(str(ps[0]["key"]), []).append(ps[0])
    parts = []
    for key in sorted(per, key=lambda k: (cycle_ms(k), k)):
        ps, cycle = sorted(per[key], key=lambda p: int(p["start_ms"])), cycle_ms(key)
        steps = [(int(b["seen_ms"]) - int(a["seen_ms"])) / 1000 for a, b in zip(ps, ps[1:]) if int(b["start_ms"]) - int(a["start_ms"]) == cycle]
        text = f"{card_words(key)} {cycle_words(cycle)}一场"
        if steps:
            text += f"（实测相邻两场查到的间隔中位 {upper_mid(steps):.1f} 秒，最短 {min(steps):.1f}、最长 {max(steps):.1f}；{len(steps)} 次）"
        parts.append(text + f"，开场前 {span_words(upper_mid([(int(p['start_ms']) - int(p['seen_ms'])) / 1000 for p in ps]))}发布")
    return "；".join(parts) or "还没有"


# 1.154.91 (the owner, with a brief on pre-open queues — FIFO's tail fills only when a one-way rush sweeps the whole price, so on
# the losing side): /preopen 排队's groups by the shares ahead of an order — 0, 1–99, 100–499, 500–1999, 2000–9999, 10,000 and more
QUEUE_BOUNDS = (100, 500, 2_000, 10_000)
QUEUE_GROUP_NAMES = ("0 份", "1–99 份", "100–499 份", "500–1999 份", "2000–9999 份", "1 万份以上")
QUEUE_GROUP_LOOKS = (("queue", "按挂上时排在前面的份数（同价位 + 更高价）分组"), ("queue_open", "按撮合开启时前面最多还剩的份数（同价位 + 更高价）分组"))


def queue_group(ahead: float) -> int:
    """The group of a number of shares ahead (QUEUE_GROUP_NAMES' index): 0 for none, then one a bound passed."""
    return 0 if ahead <= 1e-9 else 1 + sum(1 for bound in QUEUE_BOUNDS if ahead >= bound)


def queue_groups(rows: Iterable[dict], which: str = "queue") -> list[dict]:
    """1.154.91: the fresh records' first levels that are over (accounted), a side an order, grouped by the shares ahead of it in the
    record's ``which`` look — "queue", as it came on: the same price's and the higher ones'; "queue_open", as matching came on:
    what at most is left of the former (``left``) and the higher prices' then. Per group: the orders, those filled, those filled
    with the other side too, those filled alone and how many of those won, the shares filled with a result and what they made. The
    first level alone: a deeper one's price is lower, and a fill there is one-sided more often whatever its place in the queue."""
    groups: dict[int, dict] = {}
    for p in rows:
        if not p.get("fresh") or int(p.get("level") or 0) or not p.get("accounted") or not isinstance(p.get(which), dict):
            continue
        orders = p.get("orders") or {}
        filled = {side: float((orders.get(side) or {}).get("filled") or 0) for side in ("up", "down")}
        payout, price = RESULT_PAY.get(str(p.get("result") or "")), pair_quote(p)[0]
        for side in ("up", "down"):
            fig = p[which].get(side)
            if not isinstance(fig, dict):
                continue
            base = fig.get("left", fig.get("same")) if which == "queue_open" else fig.get("same")
            ahead = float(base or 0) + float(fig.get("better") or 0)
            g = groups.setdefault(queue_group(ahead), {"orders": 0, "filled": 0, "both": 0, "alone": 0, "alone_won": 0, "shares": 0.0, "pnl": 0.0})
            g["orders"] += 1
            if filled[side] <= 0:
                continue
            g["filled"] += 1
            pays = None if payout is None else payout if side == "up" else 1 - payout
            if filled["down" if side == "up" else "up"] > 0:
                g["both"] += 1
            else:
                g["alone"] += 1
                g["alone_won"] += int(pays is not None and pays > price)
            if pays is not None:
                g["shares"] += filled[side]
                g["pnl"] += (pays - price) * filled[side]
    return [{"group": n, "name": QUEUE_GROUP_NAMES[n], **groups[n]} for n in sorted(groups)]


def queue_left(pair: dict, now: dict) -> dict:
    """1.154.91 (look_open): queue_figures' figures for ``pair`` as matching came on, each side with ``left`` — at most this many of
    the shares at its price are still before it: no more than stood there as it came on (its ``queue``: orders placed after it
    join behind it), nor than stand there now besides it; 0 once it has a fill (all before it at that price went first). A side
    whose first look has no figure: what stands there now."""
    ack = pair.get("queue") if isinstance(pair.get("queue"), dict) else {}
    for side, fig in now.items():
        before = ack[side].get("same") if isinstance(ack.get(side), dict) else None
        filled = float(((pair.get("orders") or {}).get(side) or {}).get("filled") or 0)
        fig["left"] = 0.0 if filled > 0 else min(float(before), fig["same"]) if isinstance(before, (int, float)) else fig["same"]
    return now


def signed_usd(value: float) -> str:
    """+$12.40 / −$3.20 (rounded first: never −$0.00)."""
    value = round(value, 2)
    return f"{'+' if value >= 0 else '−'}${abs(value):,.2f}"


def signed_cents(value: float) -> str:
    """+3.1¢ / −47.0¢ (rounded first: never −0.0¢)."""
    value = round(value, 1)
    return f"{'+' if value >= 0 else '−'}{abs(value):.1f}¢"


def queue_group_lines(rows: Iterable[dict], which: str) -> list[str]:
    """queue_groups' groups a line each (/preopen 排队)."""
    out = []
    for g in queue_groups(rows, which):
        text = f"· 前面 {g['name']}：{g['orders']} 单，有成交 {g['filled']}（{g['filled'] / g['orders']:.0%}）"
        if g["filled"]:
            text += f"，其中两边都成交 {g['both']}"
            if g["alone"]:
                text += f"；只成交这一边 {g['alone']} 单、赢 {g['alone_won']}（{g['alone_won'] / g['alone']:.0%}）"
            if g["shares"] > 0:
                text += f"；每份盈亏 {signed_cents(g['pnl'] / g['shares'] * 100)}（合计 {signed_usd(g['pnl'])}）"
        out.append(text)
    return out


def queue_side_words(figures: dict) -> str:
    """前面 30 份（更高价 0）, the book read before our order showed on it said."""
    return (f"前面 {figures['same']:g} 份（更高价 {figures['better']:g}）"
            + ("——读到的盘口里还没有我们这一单，同价位的都比我们早" if figures.get("early") else ""))


def sniff_text(firsts: list[dict], note: str = "") -> str:
    """1.154.93: /preopen 排队's line on the read-by-id test — of the latest fresh windows' first levels, those read by their market's
    id before the category answered: how much sooner, whether they were on sale then, whether others' orders stood on them then.
    ``note``: the sniffer's own word when none was (Controller.sniff_note)."""
    sniffed = [p for p in firsts if isinstance(p.get("sniff"), dict) and p.get("seen_ms") and int(p["sniff"].get("at") or 0)]
    sooner = [p for p in sniffed if int(p["sniff"]["at"]) < int(p["seen_ms"])]
    if not sooner:
        tried = bool(sniffed) or note.startswith("按编号读了")
        return "按编号提前看（只读实验）：" + ((f"最近 {len(firsts)} 场一场也没在按链接查到之前读到" + (f"；{note}" if note else "")) if tried
                                         else note or "还没有数据")
    leads = [(int(p["seen_ms"]) - int(p["sniff"]["at"])) / 1000 for p in sooner]
    on_sale = sum(1 for p in sooner if p["sniff"].get("status", "").upper() == "REGISTERED"
                  and p["sniff"].get("trading", "").upper() in {"OPEN", "MATCHING_NOT_ENABLED"})
    read = [p for p in sooner if isinstance(p["sniff"].get("book"), dict) and "bids" in p["sniff"]["book"]]
    bid_on = [float(p["sniff"]["book"]["bids"]) + float(p["sniff"]["book"]["asks"]) for p in read]
    made = [(int(p["sniff"]["at"]) - int(p["sniff"]["created"])) / 1000 for p in sooner if int(p["sniff"].get("created") or 0)]
    return (f"按编号提前看（只读实验）：最近 {len(firsts)} 场里 {len(sooner)} 场在按链接查到之前就按市场编号读到了，早中位 {upper_mid(leads):.1f} 秒"
            f"（最多 {max(leads):.1f}）" + (f"，离 Predict 创建中位 {upper_mid(made):.1f} 秒" if made else "")
            + f"；那时 {on_sale} 场已经能下单（状态 REGISTERED）"
            + (f"；读了盘口的 {len(read)} 场里 {sum(1 for v in bid_on if v > 0)} 场那时已经有别人的单（买卖合计中位 {upper_mid(bid_on):g} 份）" if read else ""))


def queue_text(rows: Iterable[dict], now_ms: int, limit: int = QUEUE_REPORT, shown: int = QUEUE_SHOWN, sniff: str = "") -> str:
    """1.154.90: /preopen 排队 — the latest fresh windows (found at their listing and placed): the listing rhythm by card, how soon
    after the listing the orders rested, and what stood ahead of them on the book as they did (look_queue), a window a line."""
    head = "新发布的场次：一出就挂了没有、挂上时前面排了多少（北京时间）"
    rows = list(rows)  # (read more than once: the windows, the groups)
    wins = fresh_windows(rows)
    if not wins:
        return (head + "\n还没有数据：从 1.154.90 起，每发布一个新场次、两边挂上后读一次盘口记下来"
                "（只记一发布就挂的；补挂、重挂、开场前才挂的深档不记）")
    recent = wins[:limit]
    firsts = [ps[0] for ps in recent]
    lines = [f"{head}，最近 {len(recent)} 场", "发布节奏：" + cadence_text(wins)]
    gaps = [(int(p["seen_ms"]) - int(p["miss_ms"])) / 1000 for p in firsts if p.get("miss_ms") and p.get("seen_ms")]
    spans = [(int(p["placed_ms"]) - int(p["seen_ms"])) / 1000 for p in firsts if p.get("seen_ms")]
    said = []
    if gaps:
        said.append(f"查到的那一次离上一次查（那时还没发布）中位 {upper_mid(gaps):.1f} 秒（最长 {max(gaps):.1f}）——发布就在这段时间里，从发布到查到不超过这么久")
    if spans:
        said.append(f"查到→两边挂上中位 {upper_mid(spans):.1f} 秒（最长 {max(spans):.1f}）")
    if said:
        lines.append("一出就挂：" + "；".join(said))
    made = [(int(p["seen_ms"]) - int(p["listed_ms"])) / 1000 for p in firsts if p.get("listed_ms") and p.get("seen_ms")]
    if made:
        lines.append(f"Predict 记的创建时间：比我们查到早中位 {upper_mid(made):.1f} 秒（最多 {max(made):.1f}；{len(made)} 场）")
    if sniff or any(isinstance(p.get("sniff"), dict) for p in firsts):  # 1.154.93
        lines.append(sniff_text(firsts, sniff))
    looked = [p for p in firsts if isinstance(p.get("queue"), dict) and "up" in p["queue"]]
    if looked:
        mid = lambda ps, side, field: upper_mid([float(p["queue"][side][field]) for p in ps])
        alone = sum(1 for p in looked if all(float(p["queue"][s]["same"]) == 0 and float(p["queue"][s]["better"]) == 0 for s in ("up", "down")))
        lines.append(f"挂上那一刻排在我们前面的（第 1 档，{len(looked)} 场）：涨 同价位中位 {mid(looked, 'up', 'same'):g} 份、更高价中位 {mid(looked, 'up', 'better'):g} 份；"
                     f"跌 同价位中位 {mid(looked, 'down', 'same'):g} 份、更高价中位 {mid(looked, 'down', 'better'):g} 份；{alone} 场两边都没人在前面（我们是第一个）")
        deeper = [p for ps in recent for p in ps[1:] if isinstance(p.get("queue"), dict) and "up" in p["queue"]]
        if deeper:
            lines.append(f"更深的档（{len(deeper)} 条，和第 1 档一起挂上的）：同价位中位 涨 {mid(deeper, 'up', 'same'):g}、跌 {mid(deeper, 'down', 'same'):g} 份")
    opened = [p for p in firsts if isinstance(p.get("queue_open"), dict) and "up" in p["queue_open"]]
    if opened:  # 1.154.91
        left = lambda side, field: upper_mid([float(p["queue_open"][side].get(field, p["queue_open"][side]["same"])) for p in opened])
        lines.append(f"撮合开启时还排在前面的（第 1 档，{len(opened)} 场）：涨 同价位最多还剩中位 {left('up', 'left'):g} 份、更高价中位 {left('up', 'better'):g} 份；"
                     f"跌 同价位最多还剩中位 {left('down', 'left'):g} 份、更高价中位 {left('down', 'better'):g} 份")
    grouped = False
    for which, title in QUEUE_GROUP_LOOKS:  # 1.154.91: every fresh record kept, not the latest windows alone
        if groups := queue_group_lines(rows, which):
            lines += [f"{title}（已结束的第 1 档，涨跌两边各算一单）："] + groups
            grouped = True
    if grouped:
        lines.append("怎么看：排得靠后的那几组如果只成交一边的多、赢得少、每份亏，就是排在后面的单只有行情单边冲过来时才成交；"
                     "攒一两周再定要不要设“前面超过多少份就不挂 / 提前撤”")
    failed = [p for p in firsts if isinstance(p.get("queue"), dict) and p["queue"].get("error")]
    if failed:
        lines.append(f"{len(failed)} 场盘口没读成，如：{failed[0]['queue']['error']}")
    lines.append("盘口只按价位合计份数，看不出是几个人；“同价位前面”是挂上那一刻这个价已有的份数（挂上后零点几秒内进来的也算在里面，所以是最多这么多）")
    lines.append("最近几场：")
    for ps in recent[:shown]:
        p = ps[0]
        bits = [f"{day_hms(int(p['placed_ms']), now_ms)} 挂上"]
        if p.get("miss_ms") and p.get("seen_ms"):
            bits.append(f"查到离上次查 {(int(p['seen_ms']) - int(p['miss_ms'])) / 1000:.1f} 秒")
        if p.get("seen_ms"):
            bits.append(f"查到→挂上 {(int(p['placed_ms']) - int(p['seen_ms'])) / 1000:.1f} 秒")
        q = p.get("queue")
        if isinstance(q, dict) and "up" in q:
            bits.append(f"{float(pair_quote(p)[0]) * 100:g}¢ 涨 {queue_side_words(q['up'])}、跌 {queue_side_words(q['down'])}")
        elif isinstance(q, dict) and q.get("error"):
            bits.append("盘口没读成：" + str(q["error"]))
        else:
            bits.append("盘口还没读")
        if isinstance(o := p.get("queue_open"), dict) and "up" in o:  # 1.154.91
            bits.append(f"撮合开启时 涨 前面最多还剩 {o['up'].get('left', o['up']['same']):g} 份（更高价 {o['up']['better']:g}）、"
                        f"跌 最多还剩 {o['down'].get('left', o['down']['same']):g} 份（更高价 {o['down']['better']:g}）")
        lines.append(f"· {card_words(str(p.get('key') or ''))} {when(int(p['start_ms']), now_ms)} 开场的：" + "，".join(bits))
    return "\n".join(lines)


def fills_by_outcome(rows: list[dict], now_ms: int, days: int = 3) -> dict[tuple[str, int], float]:
    """The shares the mode's orders filled, by (market id, index set), for the windows of the last ``days`` days: the model
    trader's positions reconciliation counts them as recorded, not as fills of its own orders to adopt — whatever the
    mode's state (1.131.2: read off the ledger file while it is off)."""
    since = now_ms - days * core.DAY_MS
    out: dict[tuple[str, int], float] = {}
    for pair in core.paced(rows):
        if int(pair.get("start_ms") or 0) < since or not pair.get("market_id"):
            continue
        for order in (pair.get("orders") or {}).values():
            if float(order.get("filled") or 0) > 0 and order.get("index_set"):
                key = (str(pair["market_id"]), int(order["index_set"]))
                out[key] = out.get(key, 0.0) + float(order["filled"])
    return out


def unverified_outcomes(rows: list[dict], now_ms: int, days: int = 3) -> set[tuple[str, int]]:
    """The outcomes (market id, index set) where an order of this mode was sent and its fills are not known for certain
    (not order_verified: placing, open, unknown, removed with the final record unread), the windows of the last ``days``
    days: a position there may be that order's fill, the ledger a look behind the account (1.131.5: the model trader's
    positions check booked such a fill onto its own order on the same side)."""
    since = now_ms - days * core.DAY_MS
    out: set[tuple[str, int]] = set()
    for pair in core.paced(rows):
        if int(pair.get("start_ms") or 0) < since or not pair.get("market_id"):
            continue
        for order in (pair.get("orders") or {}).values():
            if order.get("index_set") and order.get("state") != "prepared" and not order_verified(order):
                out.add((str(pair["market_id"]), int(order["index_set"])))
    return out


def cards_today(rows: list[dict], now_ms: int) -> list[dict]:
    """The review page's 今日按市场 rows of this mode (1.131.5): today's windows (Beijing, by the window's start) per card
    (cards_between over today)."""
    today = dt.datetime.fromtimestamp(now_ms / 1000, core.BEIJING).date().isoformat()
    return cards_between(rows, today, today)


def week_keep(start_ms: int, week: str) -> bool:
    """Whether a window starting at ``start_ms`` belongs to ``week`` (1.154.80): "weekend" — on_weekend's span (Saturday 00:00 to
    Monday WEEKEND_END_HOUR, Beijing), "weekday" — the rest, "" — every window."""
    return not week or on_weekend(start_ms) == (week == "weekend")


def date_week(date: str, week: str) -> bool:
    """Whether the archive's counts kept for a Beijing ``date`` go with ``week`` (1.154.80). They are kept by date (方案一: no new
    count), so a Saturday or Sunday goes with the weekend, every other day with the weekdays — Monday whole, its first
    WEEKEND_END_HOUR hours the weekend's: those hours' windows archived (two days on, nothing filled) are counted as the
    weekdays' (a record or a window, never a fill or a P&L)."""
    return not week or (dt.date.fromisoformat(date).weekday() >= 5) == (week == "weekend")


def in_span(start_ms: int, date: str, first: str, last: str, week: str = "") -> bool:
    """Whether a window (its start, its Beijing ``date``) is of the days ``first``..``last`` (ISO) and of ``week`` (week_keep). By
    its date — but with a week given (1.154.82), a weekend's Monday hours go with that weekend's Sunday: days that begin on
    that Monday leave them out (they are the weekend before's), days that end on the Sunday take them in. 1.154.80 went by
    the date alone: 周末数据's spans begin on a Monday, so its 4 weekends carried a fifth one's Monday hours — a line of
    their own in 逐个周末 and their P&L in the weekend's (an outside audit, 11-28)."""
    if not week_keep(start_ms, week):
        return False
    if week and (sat := weekend_of(start_ms)):
        sunday = (dt.date.fromisoformat(sat) + dt.timedelta(days=1)).isoformat()
        if date > sunday:  # its Monday's first hours
            return first <= sunday <= last
    return first <= date <= last


def round_clock_coins() -> frozenset:
    """The coins of the cards whose windows run round the clock (1.154.80, the weekend review's 仅加密): no exchange's session and
    no CME or US hours to keep to (core.preopen_cards: WindowUpDownSpec.exchange / hours) — BTC, ETH, BNB, whose hourly and
    daily markets are theirs alone."""
    return frozenset(str(c.coin) for c in core.preopen_cards() if not getattr(c, "exchange", "") and not getattr(c, "hours", ""))


def crypto_card(card: str, coins: frozenset | None = None) -> bool:
    """Whether a card of the review (quote_of's card: "BTC 5分涨跌", "ETH 小时涨跌") is a round-the-clock one: its name begins with
    the coin (round_clock_coins)."""
    return str(card).split(" ", 1)[0] in (round_clock_coins() if coins is None else coins)


def scope_keep(scope: str) -> Any:
    """The card test of a scope (1.154.80): "crypto" — the round-the-clock cards alone (crypto_card), else every card."""
    if scope != "crypto":
        return lambda card: True
    coins = round_clock_coins()
    return lambda card: crypto_card(card, coins)


def cards_between(rows: Iterable[dict], first: str, last: str, old: ArchiveShare | None = None, since_ms: int = 0, week: str = "",
                  scope: str = "") -> list[dict]:
    """The review page's 按市场 rows of this mode over the Beijing dates ``first``..``last`` (ISO; by the window's start), per
    card, in the model trader's rows' shape (core.summary_of with settled_extras): the expectation at the order is a coin
    toss bought at the pair's price — 0.5 − price a filled share — the mean fair price 0.5, the hit rate the settled
    records' wins (a tie half). 1.151.0: any range of days (1.131.5: today's alone), each card with ``luck`` — its settled
    P&L against that expectation in σ (core.luck_of over ev_bets: a window one bet, its unhedged part at risk) — and
    ``diag``, where it was made or lost (card_diag). ``old``: the archived records (ArchiveShare: finished quotes that
    filled nothing, moved out two days on) counted in by their kept counts — records and windows only. ``since_ms`` (1.154.70:
    a version's first run): the windows starting from then on — the archive's counts, kept by date, only for the days after it.
    1.154.80: ``week`` — the weekend's windows alone, or the weekdays' (week_keep; the archive's by date: date_week) — and ``scope``
    "crypto": the round-the-clock cards alone (scope_keep)."""
    sheet, by = sheet_of(rows), {}
    spanned = sheet.span(first, last, since_ms, week, scope_keep(scope))
    for shift, card in spanned:
        by.setdefault(card.card, []).append(card)
    archived = archived_days(old, first, last, since_ms, week, scope)
    both = sheet.both(spanned, old, ("cdate",)) if archived else {}
    out = []
    for name in sorted(by.keys() | archived.keys()):
        cards = by.get(name, [])
        total = folded(LineSum, [card.total for card in cards])
        r = summary_row(name, total)
        for date in archived.get(name, ()):
            r = old.counted(r, "cdate", (name, date), both)
        luck = core.luck_of([bet for card in cards for bet in card.bets])
        out.append({"name": f"{name} · 开盘前预挂", **summary_shape(r), "preopen": True, "card": name,
                    "expected": round(total.ev, 4), "avg_fair": 0.5 if total.settled else None,
                    "hit": (r["wins"] + 0.5 * r["ties"]) / r["settled"] if r["settled"] else None, "luck": luck, "diag": diag_row(cards, luck)})
    return sorted(out, key=lambda x: (-x["records"], x["name"]))


def archived_days(old: ArchiveShare | None, first: str, last: str, since_ms: int = 0, week: str = "", scope: str = "") -> dict[str, list[str]]:
    """The archive's counts by card and date that go with a range of days (cards_between's ``old``): a card -> its dates, the earliest first."""
    if old is None:
        return {}
    after, keep, out = since_day(since_ms), scope_keep(scope), {}
    for card, date in sorted(old.lines["cdate"]):
        if first <= date <= last and date > after and date_week(date, week) and keep(card):
            out.setdefault(card, []).append(date)
    return out


def since_day(since_ms: int) -> str:
    """The Beijing date a review span from ``since_ms`` begins on, "" with none (1.154.70): the archive's counts are kept by
    date, so that day's are left out (a part of a day cannot be told from them) — the windows after it counted whole."""
    return dt.datetime.fromtimestamp(since_ms / 1000, core.BEIJING).date().isoformat() if since_ms > 0 else ""


def hours_between(rows: Iterable[dict], first: str, last: str, since_ms: int = 0, week: str = "", scope: str = "") -> list[dict]:
    """The review page's 预挂按开始小时 under 按市场, on its days (1.154.86; the owner: "复盘可以看主要盈利都在哪个时间段不" — "要，加上按小时
    的盈亏表"): every card's windows that start in one Beijing hour (00–23), the days' together — week_line's figures: what filled,
    the settled P&L against a coin toss bought at the price (预期, its deviation in σ), the hedged windows and the one-sided ones.
    The archive's records filled nothing and are counted by date alone (not by hour): left out — what filled, the P&L, the
    expectations and the win rates are whole; the windows quoted are not shown. ``week`` and ``scope`` as cards_between's."""
    hourly = gathered(LineSum, [card.hours for _, card in sheet_of(rows).span(first, last, since_ms, week, scope_keep(scope))])
    return [{**week_row(f"{h:02d} 时", hourly[h]), "hour": h} for h in sorted(hourly)]


def levels_between(rows: Iterable[dict], first: str, last: str, old: ArchiveShare | None = None, since_ms: int = 0, week: str = "",
                   scope: str = "", pick: Iterable[str] = ()) -> dict:
    """The review page's 预挂按价格档位 over the Beijing dates ``first``..``last`` (ISO; by the window's start) — under 按市场
    and on its days (1.154.35; the user, of 1.154.34's table: "这个也可以用时间选择，给这个查看方式往上调"): each level's line
    as review() makes it (review_summary with its ev_line, the highest bid first) over the windows of those days, and the
    whole's ev_line and settled P&L. ``old``: the archived records (ArchiveShare: finished quotes that filled nothing, moved
    out two days on) counted in by their kept counts — a level's records and windows on each date (ldate), never a fill.
    1.154.80: ``week`` and ``scope`` as cards_between's — but the archive keeps a level's counts by date alone, not by card: under
    scope "crypto" they are left out (``archived``, said with a scope: False — the windows counted are the working records', two days of them).
    1.155.19 (the owner, of this table: "旁边加一个可以自定义市场选择的"): ``pick`` — the cards to count (level_card keys), every card when
    empty; ``cards`` — every card with a record in the span, for the picker (level_cards). The archive's counts, by date alone, are
    left out under a pick as under scope "crypto"; ``archive_left`` says when that cost the span some (its older days' windows)."""
    sheet, picked = sheet_of(rows), frozenset(pick or ())
    spanned = sheet.span(first, last, since_ms, week, scope_keep(scope))  # 1.154.70: from a version's first run (since_day for the archive)
    chosen = [x for x in spanned if x[1].key in picked] if picked else spanned
    levels = gathered(LineSum, [card.levels for _, card in chosen])
    after = since_day(since_ms)
    counts = old is not None and scope != "crypto"
    in_range = sorted(key for key in old.lines["ldate"] if first <= key[1] <= last and key[1] > after and date_week(key[1], week)) if counts else []
    archived: dict[tuple[float, float], list[tuple]] = {}
    for key in [] if picked else in_range:
        archived.setdefault(key[0], []).append(key)
    both = sheet.both(chosen, old, ("ldate",)) if archived else {}
    out = []
    for k in sorted(levels.keys() | archived.keys(), reverse=True):  # the highest bid first
        line = levels.get(k) or LineSum()
        r = summary_row(level_name(*k), line)
        for key in archived.get(k, ()):
            r = old.counted(r, "ldate", key, both)
        out.append({**r, "price": k[0], "size": k[1], **ev_row(line)})
    total = folded(LineSum, [card.total for _, card in chosen])
    whole = summary_row("全部", total)
    cards = level_cards([card for _, card in spanned], old if counts else None, first, last, after, week)
    return {"levels": out, "ev": ev_row(total), "pnl": whole["pnl"], "settled": whole["settled"], "rebate": whole["rebate"], "cards": cards,
            **({"archived": counts and not picked} if scope or picked else {}),
            **({"pick": sorted(picked), "archive_left": bool(in_range)} if picked else {})}


def card_keys() -> dict[str, str]:
    """The review's card names (BTC 5分涨跌, 英伟达 15分涨跌: quote_of's card) to the cards' keys (BTC-5M), every pre-open card's."""
    global CARD_KEYS
    if CARD_KEYS is None:
        CARD_KEYS = {r.window_spec(r.first_start(1_800_000_000_000)).name.rsplit(" ", 1)[0]: r.key for r in core.preopen_cards()}
    return CARD_KEYS


CARD_KEYS: dict[str, str] | None = None  # card_keys, made once


def level_card(q: dict) -> str:
    """A record's card as 预挂按价格档位's picker names it (1.155.19): its key (BTC-5M) — by its card's name for a record kept without
    one (card_keys), the name itself for a card no longer quoted."""
    return q["key"] or card_keys().get(q["card"]) or q["card"]


LEVEL_GROUPS = (("crypto", "加密"), ("us", "美股"), ("other", "其他"))  # level_cards: the picker's quick picks, in their order


def level_cards(held: list[CardShift], old: ArchiveShare | None = None, first: str = "", last: str = "", after: str = "", week: str = "") -> list[dict]:
    """The cards with records in 预挂按价格档位's span, for its market picker (1.155.19): ``key`` (level_card), ``label`` — the
    chip's name on the control page (PREOPEN_MARKETS: BTC 5分, 英伟达), else the review's card name — ``group`` (LEVEL_GROUPS:
    crypto, the round-the-clock coins; us, the US stock cards; other), the ``records`` in the span — with ``old``, the archived
    ones of its dates too (kept by card and date: ``cdate``) — and the ``settled`` ones (a fill priced by the result; an archived
    record has none); in the control page's chip order, cards it does not list after them."""
    cards = {r.key: r for r in core.preopen_cards()}
    order = [code for code, _ in core.CONTROL_FORMS["PREOPEN_MARKETS"]["options"]]
    labels = dict(core.CONTROL_FORMS["PREOPEN_MARKETS"]["options"])
    coins = round_clock_coins()
    seen: dict[str, dict] = {}

    def entry(key: str, card: str) -> dict:
        c = seen.get(key)
        if c is None:
            rolling = cards.get(key)
            code = str(getattr(rolling, "short", "") or "")
            group = "us" if getattr(rolling, "hours", "") == "us" else "crypto" if crypto_card(card, coins) else "other"
            c = seen[key] = {"key": key, "label": labels.get(code) or card, "group": group, "records": 0, "settled": 0,
                             "_at": order.index(code) if code in order else len(order)}
        return c
    for card in held:
        c = entry(card.key, card.card)
        c["records"] += card.total.records
        c["settled"] += card.total.settled
    if old is not None:
        for (card, date), line in old.lines["cdate"].items():
            if first <= date <= last and date > after and date_week(date, week):
                entry(card_keys().get(card) or card, card)["records"] += line.records
    return [{k: v for k, v in c.items() if k != "_at"} for c in sorted(seen.values(), key=lambda c: (c["_at"], c["label"]))]


LEAD_BUCKETS = ((0.0, "撤单后才读到（成交时刻不详）"), (1.0, "开场前 1 分钟内"), (10.0, "开场前 1–10 分钟"), (60.0, "开场前 10–60 分钟"),
                (360.0, "开场前 1–6 小时"), (math.inf, "开场前 6 小时以上"))  # card_diag: how long before the start the first fill was seen, the earliest first
# 1.154.75 (the user: "搜索前面复盘的记录 建议多久前撤单"; "ETH 加个复盘详细的功能 下次方便分析") — cancel_study: the spans of how long before
# the start a record's first fill was seen, near the start finer than LEAD_BUCKETS, and the cancel times weighed (seconds)
CANCEL_LEADS = ((0.0, "撤单后才读到"), (30.0, "开场前 30 秒内"), (60.0, "开场前 30–60 秒"), (120.0, "开场前 1–2 分钟"), (180.0, "开场前 2–3 分钟"),
                (300.0, "开场前 3–5 分钟"), (600.0, "开场前 5–10 分钟"), (math.inf, "开场前 10 分钟以上"))
CANCEL_CUTS_S = (20, 30, 60, 90, 120, 180, 300, 600)
SHARE_EPS = 1e-6        # shares this close to none (the fills are floats) count as none: a window's two sides alike, a cut that keeps nothing
LOSS_FOCUS_SHARE = 0.6  # card_diag: two start hours carrying this much of a card's losses are named as where it lost
DIAG_MIN = 5            # ...and a pattern is named only over this many settled windows
HOUR_FLAG_Z = -3.0      # ...and one start hour's filled side as far below half as this: picked off (24 hours looked at — a −2σ hour comes by chance)


def side_won(won: int, n: int) -> float | None:
    """How far ``won`` of ``n`` coin tosses is from half, in σ (None without one)."""
    return (won - n / 2) / math.sqrt(n / 4) if n else None


def window_split(w: dict) -> dict:
    """1.154.82 (an outside audit, 11-28): a window's fills (``w``: up, down — the shares; cost_up, cost_down — what they cost;
    pnl) as a hedge and a bet: min(up, down) pairs, each paying $1 whatever the result — ``hedged``, the pairs times 1 − the two
    sides' prices paid (each side's average) — and the larger side's ``excess`` (``heavy``: which side; ``excess_cost``), a bet
    on that side alone, its P&L the window's less the hedge's (``excess_pnl``). Until 1.154.82 a window both sides of which
    filled at all was hedged: Up 30 and Down 5 at 47¢, Down won, −$11.45 all of it under 两边都成交 — 5 pairs made $0.30, the
    25 Up shares lost $11.75 — and the window out of the one-sided ones' win rate."""
    up, down = w["up"], w["down"]
    p_up = w["cost_up"] / up if up > 0 else 0.0
    p_down = w["cost_down"] / down if down > 0 else 0.0
    w["hedged"] = min(up, down) * (1 - p_up - p_down)
    w["excess"] = abs(up - down) if abs(up - down) > SHARE_EPS else 0.0
    w["heavy"] = "up" if up > down else "down"
    w["excess_cost"] = w["excess"] * (p_up if up > down else p_down)
    w["excess_pnl"] = w["pnl"] - w["hedged"]
    return w


def card_diag(qs: list[dict], luck: dict | None = None) -> dict:
    """Where one card's money was made or lost over its quotes ``qs`` (quote_of; a range of days) — the review page's breakdown
    under a line of 按市场 (1.151.0). A window (its levels and re-quotes together: one coin toss) counts once:
      one — the windows only one side of which filled, the result up or down: how often the filled side won, against the
            half a coin toss gives (z). A 49¢ bid is taken by whoever wants the other side: far fewer than half won is someone
            who knew the direction when they took it (the gold windows of CME's shut, 11-16: every filled side lost).
            1.154.82 (an outside audit, 11-28): and a window both sides of which filled unequally, for its larger side's
            excess (window_split) — and beside the windows, the shares: how many, how many won, what they cost, their P&L
            against a coin toss's (``ev``) in σ (``pnl_z``, a window one toss): four small wins and one big loss won 80% of
            the windows and 17% of the shares;
      both — the windows both sides of which filled: the pairs hedged, each costing under $1, what they made (``hedged``;
             1.154.82: not the whole window's P&L — an excess on one side is a bet, under ``one``);
      hours — by the start hour (Beijing): windows filled, settled, P&L, the one-sided ones won — a loss gathered on a few
              hours is a time something is known ahead;
      lead — by how long before the start the first fill was seen (fill_ms, 1.151.0 on; older fills say nothing);
      sides, levels — by side (each order its own bet) and by price;
      notes — what the figures say, in words (only what DIAG_MIN windows or more bear out)."""
    return diag_row([CardShift.of(qs)], luck)


def diag_terms(qs: list[dict]) -> tuple[DiagSum, dict[int, GroupSum], dict[int, GroupSum]]:
    """card_diag's windows as sums, over records with a fill (``qs``, quote_of) of whole windows: all of them; by the Beijing hour they
    start; by how long before the start their first fill was seen (the place in LEAD_BUCKETS; -1: not kept)."""
    pause()
    windows: dict[str, dict] = {}
    for q in paced(qs):
        if q["filled"] <= 0:
            continue
        w = windows.setdefault(q["window"], {"hour": q["hour"], "up": 0.0, "down": 0.0, "cost_up": 0.0, "cost_down": 0.0, "pnl": 0.0, "settled": 0, "records": 0,
                                             "result": "", "lead": None})
        w["up"] += q["filled_up"]
        w["down"] += q["filled_down"]
        w["cost_up"] += q["filled_up"] * q["price"]
        w["cost_down"] += q["filled_down"] * q["price"]
        w["records"] += 1
        if q["settled"]:
            w["pnl"] += q["pnl"]
            w["settled"] += 1
        w["result"] = w["result"] or q["result"]
        if q.get("fill_lead_min") is not None:
            w["lead"] = q["fill_lead_min"] if w["lead"] is None else max(w["lead"], q["fill_lead_min"])
    pause()
    every: list[DiagSum] = []
    hours: dict[int, list[GroupSum]] = {}
    leads: dict[int, list[GroupSum]] = {}
    for w in windows.values():
        done = w["settled"] == w["records"]  # every filled level of the window priced by the result
        window_split(w)  # (1.154.82: an unequal window's excess a one-sided bet)
        one = w["excess"] > 0 and done and w["result"] in {"up", "down"}
        won = one and w["result"] == w["heavy"]
        both = w["up"] > 0 and w["down"] > 0
        every.append(DiagSum(1, int(done), int(one), int(won), *((w["excess_pnl"], w["excess"] * 0.5 - w["excess_cost"],  # (a coin toss: 50¢ a share)
                                                                 w["excess"] ** 2 * 0.25, w["excess"], w["excess"] if won else 0.0, w["excess_cost"])
                                                                if one else (0.0,) * 6),
                             int(both), int(both and done), w["hedged"] if both and done else 0.0, int(both and one), int(both and won)))
        line = GroupSum(1, int(done), w["pnl"], int(one), int(won))
        hours.setdefault(w["hour"], []).append(line)
        lead = w["lead"]
        leads.setdefault(-1 if lead is None else next(i for i, (bound, _) in enumerate(LEAD_BUCKETS) if lead < bound), []).append(line)
    return folded(DiagSum, every), {k: folded(GroupSum, v) for k, v in hours.items()}, {k: folded(GroupSum, v) for k, v in leads.items()}


def diag_row(cards: list[CardShift], luck: dict | None = None) -> dict:
    """card_diag of the records summed in ``cards``."""
    diags = [card.diag for card in cards]
    d = folded(DiagSum, [x for x, _, _ in diags])

    def line(name: str, g: GroupSum) -> dict:
        return {"name": name, "windows": g.windows, "settled": g.settled, "pnl": round(g.pnl, 4), "one": g.one, "won": g.won}
    one = {"name": "只成交一边", "windows": d.one, "settled": d.one, "pnl": round(d.pnl, 4), "one": d.one, "won": d.won, "z": side_won(d.won, d.one),
           "shares": round(d.shares, 4), "won_shares": round(d.won_shares, 4), "cost": round(d.cost, 4), "ev": round(d.ev, 4),
           "pnl_z": round((d.pnl - d.ev) / math.sqrt(d.var), 2) if d.var > 1e-12 else None}
    # 1.154.82: both sides' P&L the pairs' alone
    both = {"name": "两边都成交", "windows": d.both, "settled": d.both_done, "pnl": round(d.hedged, 4), "one": d.both_one, "won": d.both_won}
    by_hour, by_lead = gathered(GroupSum, [x for _, x, _ in diags]), gathered(GroupSum, [x for _, _, x in diags])
    hours = [line(f"{h:02d}:00", by_hour[h]) for h in sorted(by_hour)]
    leads = [line(name, by_lead[i]) for i, (_, name) in enumerate(LEAD_BUCKETS) if i in by_lead]
    if -1 in by_lead and leads:
        leads.append(line("没记录（1.151.0 之前的成交）", by_lead[-1]))
    prices = gathered(LineSum, [card.prices for card in cards])
    sides = [card.sides for card in cards]
    return {"windows": d.windows, "one": one, "both": both, "hours": hours, "lead": leads,
            "sides": [side_row(name, folded(SideSum, [x[i] for x in sides])) for i, name in enumerate(("涨", "跌"))],
            "levels": [{**summary_row(f"{price * 100:g}¢", prices[price]), "price": price, **ev_row(prices[price])}  # (ev_line: 1.154.34)
                       for price in sorted(prices, reverse=True) if prices[price].filled > 0],
            "notes": diag_notes(d.done, one, hours, leads, luck),
            "cancel": cancel_row([card.cancel for card in cards])}  # 1.154.75: 撤单时间参考


def cancel_study(qs: list[dict]) -> dict:
    """1.154.75 (the user: "搜索前面复盘的记录 建议多久前撤单"): a card's settled records (quote_of) by how long before the start their
    first fill was seen — fill_lead_min: when the bot first saw it, its account snapshot's pace behind the fill itself (seconds,
    a minute with tens of thousands of orders) — each span's records, the one-sided ones, the P&L; and each cancel time of
    CANCEL_CUTS_S weighed on them — what would still have filled, and kept; what would not, and been spared (avoided). Records
    without the time (fills before 1.151.0) are counted apart. A record its own sample (its level, its attempt): the cut falls
    between the fills of one window's levels.
    1.154.82 (an outside audit, 11-28): weighed side by side and share by share (fill_seen: each increment as it was seen; for
    a fill before 1.154.82 every share at its order's first one) — at a cut, the shares seen at least that long before the
    start still fill, at their side's P&L; those seen later, up to the record's own cancel, are avoided. The record as a whole
    on its earliest fill kept a pair whose second side came after the cut hedged (Up seen five minutes ahead, Down 30 s, Down
    won: +$1.20 kept at a 5-minute cut, where Up alone lost $9.40 — and the text named that cut the best). A cut at or under
    the record's own cancel lead (cancel_lead_s) keeps every share: they did fill with that cancel (the default 20 s row
    "avoided" the fills read after that very cancel). And a share first seen after the record's own cancel went out (the read
    after it, a minute or minutes on) has no time to weigh: ``late`` at every longer cut, neither kept nor avoided; ``known``,
    a cut's P&L without those shares at all, is what cancel_study_text compares the cuts on."""
    return cancel_row([cancel_terms(qs)])


def cancel_terms(qs: list[dict]) -> tuple[CancelSum, dict[int, LeadSum], tuple[CutSum, ...]]:
    """cancel_study's records as sums (``qs``: quote_of): all of them; by the span their first fill was seen in (the place in
    CANCEL_LEADS); at each cut of CANCEL_CUTS_S — the shares kept and their P&L, the P&L avoided, the shares of no time (``late``: seen after
    the record's own cancel) and their P&L, and the P&L of those among the kept (a cut at or under its own cancel lead keeps them)."""
    pause()
    every: list[CancelSum] = []
    leads: dict[int, list[LeadSum]] = {}
    cuts: list[list[CutSum]] = [[] for _ in CANCEL_CUTS_S]
    for q in qs:
        if not q["settled"]:
            continue
        pause()
        sides = [side for side in ("up", "down") if q[f"filled_{side}"] > 0]
        if q.get("fill_lead_min") is None or any(q["side_pnl"][side] is None for side in sides):
            every.append(CancelSum(unknown=1))
            continue
        lead = q["fill_lead_min"] * 60
        leads.setdefault(next(i for i, (bound, _) in enumerate(CANCEL_LEADS) if lead < bound), []).append(LeadSum(1, int(len(sides) == 1), q["pnl"]))
        own = q.get("cancel_lead_s") or 0.0  # (no cancel kept: the start, past which nothing fills)
        legs = []
        for side in sides:
            filled, trail = q[f"filled_{side}"], (q.get("fill_seen") or {}).get(side) or ()
            by = lambda moment, filled=filled, trail=trail: min(filled, max((f for ms, f in trail if ms <= moment), default=0.0))  # the shares seen by then
            legs.append((filled, q["side_pnl"][side] / filled, by, by(q["start_ms"] - own * 1000)))  # (seen by its own cancel: the rest came in a read after it)
        late, late_pnl = sum(filled - timed for filled, _, _, timed in legs), sum((filled - timed) * per for filled, per, _, timed in legs)
        every.append(CancelSum(1, q["pnl"], 0, int(late > SHARE_EPS), late_pnl))
        for i, cut in enumerate(CANCEL_CUTS_S):
            if cut <= own:
                kept, pnl = sum(filled for filled, _, _, _ in legs), sum(filled * per for filled, per, _, _ in legs)
                cuts[i].append(CutSum(int(kept > SHARE_EPS), pnl, 0.0, 0, 0.0, late_pnl))
                continue
            held = [(by(q["start_ms"] - cut * 1000), per, timed) for _, per, by, timed in legs]
            cuts[i].append(CutSum(int(sum(kept for kept, _, _ in held) > SHARE_EPS), sum(kept * per for kept, per, _ in held),
                                  sum((timed - kept) * per for kept, per, timed in held), int(late > SHARE_EPS), late_pnl, 0.0))
    return folded(CancelSum, every), {k: folded(LeadSum, v) for k, v in leads.items()}, tuple(folded(CutSum, x) for x in cuts)


def cancel_row(sums: list[tuple]) -> dict:
    """cancel_study of the records summed (cancel_terms) in ``sums``."""
    every, by_lead = folded(CancelSum, [x for x, _, _ in sums]), gathered(LeadSum, [x for _, x, _ in sums])
    buckets = [{"name": name, "n": b.n, "one": b.one, "pnl": round(b.pnl, 4), "avg": round(b.pnl / b.n, 4)}
               for i, (_, name) in enumerate(CANCEL_LEADS) if (b := by_lead.get(i)) is not None]
    cuts = []
    for i, cut in enumerate(CANCEL_CUTS_S):
        c = folded(CutSum, [x[i] for _, _, x in sums])
        cuts.append({"s": cut, "label": f"开场前 {cut} 秒" if cut < 120 else f"开场前 {cut // 60} 分钟", "n": c.n, "pnl": round(c.pnl, 4), "avoided": round(c.avoided, 4),
                     "late_n": c.late_n, "late_pnl": round(c.late_pnl, 4), "known": round(c.pnl - c.timeless, 4)})
    return {"n": every.n, "pnl": round(every.pnl, 4), "unknown": every.unknown, "late_n": every.late_n, "late_pnl": round(every.late_pnl, 4),
            "buckets": buckets, "cuts": cuts}


def cancel_study_text(name: str, study: dict, cancel_s: int | None = None, pre_s: int | None = None) -> str:
    """cancel_study in a few lines (/export 预挂明细): the spans, the cancel times, and the one that would have kept the most —
    1.154.82 (an outside audit, 11-28): compared on what is known (``known``: the shares read after their record's own cancel
    left out of every cut, and said apart), not on a figure nobody has. 1.155.40: ``pre_s`` — a US stock card's pre-market cancel time
    (PREOPEN_US_PRE_CANCEL_SECONDS, where it is set and the pre-market quoted), said beside the card's own."""
    usd = lambda x: f"{'+' if x >= 0 else '−'}${abs(x):,.2f}"
    if not study["n"]:
        return f"{name}：这段时间没有记下成交时刻的已结算成交" + (f"（{study['unknown']} 条是 1.151.0 之前的，没记时刻）" if study["unknown"] else "")
    lines = [f"📊 {name}：{study['n']} 条已结算的成交，合计 {usd(study['pnl'])}" + (f"（另 {study['unknown']} 条没记成交时刻）" if study["unknown"] else "")
             + ((f"；现在开场前 {cancel_s} 秒撤单" + (f"（盘前开始的场次 {pre_s} 秒）" if pre_s and pre_s != cancel_s else "")) if cancel_s else "")]
    lines.append("按第一次看到成交的时刻：" + "；".join(f"{b['name']} {b['n']} 条 {usd(b['pnl'])}" for b in study["buckets"]))
    lines.append("如果开场前多久撤单（每一边的成交看到得早于它的照样成交，其余的避开；不早于当时撤单时间的照实际算）：" + "；".join(
        f"{c['label']} 还成交 {c['n']} 条 {usd(c['pnl'])}" + (f"（另 {c['late_n']} 条撤单后才读到，时刻不详 {usd(c['late_pnl'])}）" if c.get("late_n") else "")
        for c in study["cuts"]))
    best = max(study["cuts"], key=lambda c: c.get("known", c["pnl"]))
    late = study.get("late_n") or 0
    lines.append(f"这些成交里，{best['label']}撤单留下的最多（{usd(best.get('known', best['pnl']))}，避开 {usd(best['avoided'])}）"
                 + (f"——不算当时撤单后才读到的 {late} 条（{usd(study['late_pnl'])}）：它们的成交时刻不详，现在的撤单时间下照样成交，提前撤能不能避开看不出来" if late else "")
                 + "。成交时刻按机器人第一次看到算，比真实成交晚几秒到一分钟，所以靠近开场的几档会偏乐观；样本少的时候差几十美元是运气")
    return "\n".join(lines)


def diag_notes(settled: int, one: dict, hours: list[dict], leads: list[dict], luck: dict | None) -> list[str]:
    """What card_diag's figures say, in words — each only when DIAG_MIN settled windows or more bear it out (``settled``: those there are)."""
    usd = lambda x: f"{'+' if x >= 0 else '−'}${abs(x):,.2f}"
    if not settled:
        return ["这段时间还没有结算的成交"]
    notes = []
    if luck and luck.get("bets"):
        gap, z = luck["pnl"] - luck["ev"], luck["z"]
        if luck["sigma"] <= 0:
            pass
        elif z <= -2:
            notes.append(f"实际比五五开的预期少 {usd(gap).lstrip('−')}（偏离 {core.sigma_text(z)}）：不像运气，下面找是哪几场、什么时候成交的")
        elif z >= 2:
            notes.append(f"实际比五五开的预期多 {usd(gap).lstrip('+')}（偏离 {core.sigma_text(z)}）")
        else:
            notes.append(f"实际和五五开的预期差 {usd(gap)}，偏离 {core.sigma_text(z)}，还在运气范围内（±2σ）" + ("；有结果的不到 30 场，样本少" if luck["bets"] < 30 else ""))
    if one["one"] >= DIAG_MIN:
        rate = one["won"] / one["one"]
        # 1.154.82 (an outside audit, 11-28): the shares beside the windows — four small wins and one big loss won 80% of the
        # windows, 17% of the shares and $36.40 less than it paid, and the note said no side was picked off. Said only when the
        # windows won half or more AND the one-sided P&L is not clearly under a coin toss's (pnl_z above −2σ) AND half the shares won
        shares, pz = one.get("shares") or 0.0, one.get("pnl_z")
        by_share = one.get("won_shares", 0.0) / shares if shares > 0 else None
        count = lambda x: f"{x:,.0f}" if abs(x - round(x)) < 1e-6 else f"{x:,.2f}"
        size = (f"按份数 {count(shares)} 份赢 {count(one.get('won_shares', 0.0))} 份（{by_share:.0%}），花 {usd(one.get('cost', 0.0)).lstrip('+')}，盈亏 {usd(one['pnl'])}"
                if by_share is not None else "")
        if one["z"] is not None and one["z"] <= -2:
            notes.append(f"只成交一边的 {one['one']} 场里，成交那边只赢了 {one['won']} 场（{rate:.0%}，五五开该一半，偏离 {core.sigma_text(one['z'])}）："
                         "吃你单的人多半在知道方向时才来吃，是逆向选择，不是运气")
        elif rate < 0.5:
            notes.append(f"只成交一边的 {one['one']} 场里成交那边赢 {one['won']} 场（{rate:.0%}），比一半少，但整张卡偏离 {core.sigma_text(one['z'])} 还在运气范围内"
                         + (f"；不过{size}，比五五开的预期偏离 {core.sigma_text(pz)}：输的是大单，这就不像运气了" if pz is not None and pz <= -2 and size else ""))
        elif pz is not None and pz <= -2:
            notes.append(f"只成交一边的 {one['one']} 场按场次赢 {one['won']} 场（{rate:.0%}），{size}，比五五开的预期偏离 {core.sigma_text(pz)}："
                         "输的是大单——成交得多的那几场多半是知道方向的人来吃的，是逆向选择，不是运气")
        elif by_share is not None and by_share < 0.5:
            luck_word = f"；按份数算比五五开的预期偏离 {core.sigma_text(pz)}，还在运气范围内，再多些场次再下结论" if pz is not None else ""
            notes.append(f"只成交一边的 {one['one']} 场按场次赢 {one['won']} 场（{rate:.0%}），{size}：赢的多是小单、输的多是大单{luck_word}")
        else:
            notes.append(f"只成交一边的 {one['one']} 场里成交那边赢 {one['won']} 场（{rate:.0%}）" + (f"，{size}" if size else "") + "，整张卡没有被单边挑着吃的迹象")
    for h in hours:  # one start hour picked off — the rest of the card can hide it; −3σ, a day's 24 hours being looked at
        z = side_won(h["won"], h["one"])
        if h["one"] >= DIAG_MIN and z is not None and z <= HOUR_FLAG_Z:
            notes.append(f"{h['name']}（北京时间）开始的场次只成交一边的 {h['one']} 场里，成交那边赢 {h['won']} 场（偏离 {core.sigma_text(z)}）："
                         "这个钟点是被知道方向的人挑着吃（逆向选择），不是运气")
    losing = sorted((h for h in hours if h["pnl"] < 0 and h["settled"]), key=lambda h: h["pnl"])
    loss = -sum(h["pnl"] for h in losing)
    if settled >= DIAG_MIN and losing and loss > 0 and len([h for h in hours if h["settled"]]) >= 3:
        top = losing[:2]
        share = -sum(h["pnl"] for h in top) / loss
        if share >= LOSS_FOCUS_SHARE:
            notes.append(f"亏损集中在 {'、'.join(h['name'] for h in top)}（北京时间）开始的场次：{usd(sum(h['pnl'] for h in top))}，占这段亏损的 {share:.0%}"
                         "——看这几个钟点标的是不是休市、刚开盘或有固定的消息")
    early = [x for x in leads if x["name"] in {"开场前 1–6 小时", "开场前 6 小时以上"}]
    late = [x for x in leads if x["name"] in {"开场前 1 分钟内", "开场前 1–10 分钟", "开场前 10–60 分钟"}]
    early_n, late_n = sum(x["settled"] for x in early), sum(x["settled"] for x in late)
    if early_n >= DIAG_MIN and late_n >= DIAG_MIN:
        early_pnl, late_pnl = sum(x["pnl"] for x in early), sum(x["pnl"] for x in late)
        if early_pnl < 0 <= late_pnl or early_pnl / early_n < late_pnl / late_n - 0.5:
            notes.append(f"开场前 1 小时以上就成交的 {early_n} 场 {usd(early_pnl)}，1 小时内成交的 {late_n} 场 {usd(late_pnl)}：越早被吃越亏，"
                         "说明来吃的人提前就知道了什么（休市、开盘跳空这类）")
    return notes


def removable_ids(pair: dict) -> list[str]:
    """The pair's orders a removal can still withdraw (1.141.0): sent — an id — and not ended."""
    return [str(o["id"]) for o in (pair.get("orders") or {}).values() if o.get("id") and o.get("state") not in TERMINAL]


def resting_orders(pair: dict, now_ms: int) -> int:
    """The pair's orders that may be on the book now (1.141.0): in a state that may rest, the signed expiry still ahead; none
    for an accounted pair."""
    if pair.get("accounted"):
        return 0
    end = int(pair.get("expires") or 0) * 1000 or int(pair.get("start_ms") or 0)
    if now_ms >= end:
        return 0
    return sum(1 for o in (pair.get("orders") or {}).values() if o.get("state") in MAY_REST)


def awaiting_result(pair: dict, now_ms: int, days: int = 3) -> bool:
    """A window with fills whose result is not booked yet (1.154.26, the audit of 11-18, 8): not accounted, something filled
    as far as its orders' records say, its start within ``days`` — a market that never gives its result is not waited for
    longer. A filled pair is accounted by settle_pair alone, on Predict's result; with the mode switched off the wind-down
    ended once nothing could rest and the fills were read — minutes after the cancels, the windows not yet run — and then
    nothing settled it: its loss was in no day's P&L, outside LIVE_MAX_DAILY_LOSS_USD, until the mode was next switched on
    (and then booked on that day). The wind-down goes on for these (Controller.wound_up), and a start with the mode off
    takes them up (LiveBot.preopen_left)."""
    if pair.get("accounted") or int(pair.get("start_ms") or 0) < now_ms - days * core.DAY_MS:
        return False
    return any(float(o.get("filled") or 0) > 0 for o in (pair.get("orders") or {}).values())


def awaiting_finals(pair: dict, now_ms: int, days: int = 3) -> int:
    """The pair's withdrawn orders whose final fills are still unread ("removed"), its window within unverified_outcomes'
    ``days``; none for an accounted pair.

    1.150.0 (Audit XR-PRELATE-CRASHED): PRE-LATE-FILL ends an order off the book only by a read made LATE_FILL_MS after it
    left, and leaves that read to the cancellation loop (remove_pairs skips launch_reconcile while finals_wait is ahead).
    A crashed controller — still attached, alive False — has no loop: an operator's withdrawal on it (/preopen pause, /live
    cancel all, the emergency stop: withdraw_all) leaves its orders "removed", and with the mode then off nothing ever read
    them — the wind-down start (LiveBot.preopen_leftovers) counted only orders that may rest (resting_orders, MAY_REST),
    which "removed" is not. Their pairs stayed unaccounted and their outcomes in unverified_outcomes for 3 days: the model
    trader's positions check held those outcomes all that time (live_late_fills skipped a genuine late fill of its own
    there past its 2-day window — exposure, P&L and the day's loss stop missed it; live_unexplained kept an unknown order
    reserved), where 1.149.0 read the records at the withdrawal. Counted here as well, they start a wind-down controller
    that only reads (nothing new goes out, nothing is left to cancel): its loop reads each record once LATE_FILL_MS has
    passed, the pair is accounted, it stops itself (wound_up) and, nothing left, is not started again. Should Predict's
    reads keep failing it stops after FINALS_WAIT_MS and the apply its stop calls starts it again — reads only, until a read
    succeeds, the give-up (a read past start + GIVE_UP_MS ends the order) or the window leaves this span.

    1.154.33 (an outside review, R09): and the orders that may have been sent — open, placing, unknown — whose signed expiry
    passed while no controller ran. The process's own stop leaves the orders on the book (LiveBot.run: the next controller
    takes them over), so a start with the mode off finds them as they were: resting_orders counts an order only until its
    expiry, it is not "removed", and with nothing filled on record awaiting_result does not name its pair either. What they
    matched in the minutes the process was down went unread for as long as the mode stayed off — out of the day's P&L and
    the loss stop, their outcomes held from the model trader's positions check for 3 days — unless some other order of the
    mode still rested (the wind-down that starts then takes over every record). Counted here, they start that wind-down
    controller themselves: adopt closes their pairs, cancel_pair reads each record (the removal answered noop, or the hash
    looked up) and settle_pair books what filled. (After the expiry: no order is counted twice, resting_orders took it until
    then; a "prepared" one was never sent, nothing to read.)"""
    if pair.get("accounted") or int(pair.get("start_ms") or 0) < now_ms - days * core.DAY_MS:
        return 0
    end = int(pair.get("expires") or 0) * 1000 or int(pair.get("start_ms") or 0)  # (resting_orders' own end)
    return sum(1 for o in (pair.get("orders") or {}).values()
               if o.get("state") == "removed" or (now_ms >= end and o.get("state") in {"open", "placing", "unknown"}))


def refused_pair(pair: dict) -> bool:
    """Whether Predict refused one of the pair's orders — outright (rejected: not the rate limiter's) or once on the book (a
    deferred refusal: refused)."""
    return any(o["state"] == "rejected" and not o.get("limited") or o.get("refused") for o in pair["orders"].values())


def refusal_words(pair: dict) -> str:
    """Why Predict refused the pair, in a few words for the status (1.154.65): the first refused order's — a deferred refusal by
    its record's status, an outright one by Predict's answer, named where it is one of the known kinds, else as it came."""
    for o in pair["orders"].values():
        if o.get("refused"):
            why = str(o.get("refused_why") or "")
            if balance_refused(pair):  # 1.154.83: its market's bids past the balance then — not counted against the window
                return f"挂上后被 Predict 作废（{why or '没说原因'}；当时这一场两边挂单合计超过余额，不算次数）"
            return f"挂上后被 Predict 作废（{why or '没说原因'}，多半是 post-only 会吃单）"
    for o in pair["orders"].values():
        if o["state"] == "rejected" and not o.get("limited"):
            return refusal_kind(str(o.get("error") or ""))
    return ""


def refusal_kind(text: str) -> str:
    """Predict's refusal of an order in words: post-only would cross, the balance, the allowance, the expiry, the market not
    taking orders, the price, the signature — else the answer as it came (its first 60 characters)."""
    low = text.lower()
    if ("post" in low and "only" in low) or "cross" in low or "would match" in low or "would take" in low:
        return "post-only 会吃单（挂价碰到了对面已有的卖价）"
    if "insufficient" in low or "balance" in low or "collateral" in low or "fund" in low:
        return "余额不足"
    if "allowance" in low or "approv" in low:
        return "授权额度不足"
    if "expir" in low:
        return "到期时间不合规"
    if any(w in low for w in ("not open", "closed", "paused", "halt", "resolved", "not active", "inactive", "not tradable", "trading is", "trading not",
                              "not trading", "trading disabled")):
        return "市场现在不接受下单"
    if "tick" in low or "price" in low:
        return "价格不合规"
    if "signature" in low or "nonce" in low or "salt" in low:
        return "订单签名或字段被拒"
    return (text.strip() or "没说原因")[:60]


def balance_refused(pair: dict) -> bool:
    """Whether Predict invalidated an order of the pair while its market's bids were past the balance (refusal_context, 1.154.81) —
    a refusal not named a post-only crossing (1.154.82). What PREOPEN_BALANCE_CAP holds a level back for (1.154.83): the balance's
    doing, not the window's (counts_against). Read off the refused orders' own figures: the refusals since 1.154.81 too."""
    for o in (pair.get("orders") or {}).values():
        ctx = o.get("refused_ctx")
        if (o.get("refused") and isinstance(ctx, dict) and not ctx.get("crossing") and float(ctx.get("balance") or 0) > 0
                and float(ctx.get("usd") or 0) > float(ctx["balance"]) + 1e-9):
            return True
    return False


def counts_against(pair: dict) -> bool:
    """Whether a withdrawn record counts against its window's MAX_ATTEMPTS: one that ended by its own failure (a side not
    confirmed, a side ended unfilled — an external cancel, a deferred refusal — the market's status) does; one withdrawn
    for what was not the window's doing (a settings change, the mode stopped, an operator's stop — the mode or LIVE
    paused, /live cancel all, the emergency stop, at any book size: Audit PRE-PAUSE-STRIKES — and the stock guard) does not
    (1.131.6: a day of settings changes used up the three quotes of every window listed the day before). Marked on the
    record (free); an older record by its reason."""
    if pair.get("free"):
        return False
    # 1.154.83: nor one Predict invalidated past the balance (balance_refused) — held back while the market has no room
    # (PREOPEN_BALANCE_CAP), quoted again once it has: three of them ended the level for its window, the balance back or not.
    # Placed with the cap off (cap_off) it counts, as before: placed again and again past the balance, refused again and again
    if balance_refused(pair) and not pair.get("cap_off"):
        return False
    reason = str(pair.get("reason") or "")
    return not any(word in reason for word in FREE_REASONS)


def window_strikes(rows: Any) -> dict[str, int]:
    """Record key (a window's level) -> its quotes that ended by its own failure (counts_against), the superseded ones included."""
    out: dict[str, int] = {}
    for p in rows:
        if p.get("accounted") and p.get("phase") != "active" and counts_against(p):
            out[record_key(p)] = out.get(record_key(p), 0) + 1
    return out


SIDE_WORDS = {"up": "涨", "down": "跌"}
ORDER_WORDS = {"open": "还没确认撤掉", "placing": "下单结果还不知道", "unknown": "下单结果还不知道", "removed": "已撤，成交还没核对", "final": "已核对",
               "prepared": "还没发出", "not_sent": "没发出", "rejected": "被拒绝", "not_found": "查不到"}  # an order's state in a notice (1.155.51: the code's own words stood there)


def order_brief(row: dict, outcome: str = "") -> str:
    """An open order of the account in a few words (/preopen check: the ones neither strategy recorded): its id, side — and the
    ``outcome`` it bids on, where the caller knows it (1.155.50) —, price and shares as the record states them, the market's title
    when it carries one."""
    import live
    order = row.get("order") if isinstance(row.get("order"), dict) else {}
    market = row.get("market") if isinstance(row.get("market"), dict) else {}
    try:
        maker, taker = D(str(order.get("makerAmount") or 0)), D(str(order.get("takerAmount") or 0))
        buy = int(order.get("side") or 0) == 0
        shares = live.from_wei(int(str(row.get("amount") or (taker if buy else maker) or 0)))
        price = float((maker / taker) if buy and taker else (taker / maker) if maker else 0)
    except (ValueError, ArithmeticError, TypeError):
        shares, price, buy = 0.0, 0.0, True
    title = str(market.get("title") or market.get("question") or market.get("slug") or "")
    return f"#{row.get('id')} {'买' if buy else '卖'}{outcome} {core.cents(price) if price else '?'}×{shares:g}" + (f" {title[:28]}" if title else "") + f"（{row.get('status') or '?'}）"


def record_key(pair: dict) -> str:
    """A record's key without its attempt (a superseded record's key carries the attempt after '@'): the window's slug,
    with '#<level>' for a deeper price level (1.129.0)."""
    return str(pair.get("slug") or "").split("@")[0]


def order_token(order: dict) -> str:
    """The outcome token a record's order was signed for ("" for one without a signed body, or one whose body is not the
    shape the placement writes): what Ledger.index counts a record's tokens by — at every save, so nothing here may fail
    on a record's shape."""
    signed = signed_of(order.get("body")) if isinstance(order, dict) else {}
    return str(signed.get("tokenId") or signed.get("positionId") or "")  # (1.155.38: a Predict-protocol order's outcome is its positionId)


def window_of(pair: dict) -> str:
    """The window's slug behind a record's key."""
    return record_key(pair).split("#")[0]


def count_text(rounds: int, levels: int) -> str:
    """So many rounds — and so many levels where those are more: "3 场", "3 场 12 档"."""
    return f"{rounds} 场" + (f" {levels} 档" if levels != rounds else "")


def rounds_text(keys: Iterable[str]) -> str:
    """count_text of these records or candidates, by their keys ('#<level>' for a deeper one). 1.155.50 (the walk-through of 12-24): several
    of /preopen's lines counted the levels and called them 场 — "队列 84 场" for twelve rounds of seven levels each."""
    keys = [str(k).split("@")[0] for k in keys]
    return count_text(len({k.split("#")[0] for k in keys}), len(keys))


def one_a_round(pairs: Iterable[dict]) -> list[dict]:
    """The first of these records (or candidates) of every round, the order kept: for a list that names rounds — /preopen check named the
    same one once for each of its levels (1.155.50)."""
    first: dict[str, dict] = {}
    for p in pairs:
        first.setdefault(window_of(p), p)
    return list(first.values())


RESULT_PAY = {"up": 1.0, "down": 0.0, "split": 0.5}  # a settled pair's result -> what its 涨 side pays a share (settle_pair's ``up``)


def file_day_pnl(rows: Iterable[dict], day: str) -> float:
    """A Beijing day's accounted P&L over records read from the file (LiveBot.preopen_file_day, the mode off), on Ledger.day_pnl's
    terms (1.154.76, an outside audit, P1-2): a P&L change learned on a later day (late_entries) on that day, off the pair's own."""
    total = 0.0
    for p in rows:
        late = late_entries(p)
        if p.get("accounted_day") == day:
            total += float(p.get("pnl") or 0) - sum(x for _, x in late)
        total += sum(x for d, x in late if d == day)
    return total


def settled_pnl(row: dict) -> float | None:
    """1.155.62: a record's P&L where the review counts it settled — accounted, a fill on either side (quote_made's ``settled``) — and
    None where it does not: what the ledger files it by (Ledger.file_settled) and money_lines counts."""
    if not row.get("accounted"):
        return None
    orders = row.get("orders") or {}
    try:
        if float((orders.get("up") or {}).get("filled") or 0) + float((orders.get("down") or {}).get("filled") or 0) <= 0:
            return None
        return float(row.get("pnl") or 0)
    except (TypeError, ValueError, AttributeError):
        return None  # (a figure that is no number: not among them — the review itself stumbles on it, and says so)


def day_line(rows: Iterable[dict]) -> dict:
    """1.155.62: settled records accounted on one Beijing day as a line of the review page's tiles: how many, won, lost or even by the
    sign of what each gave its own day — its P&L less what was learned of it on later days (late_entries: those count on theirs) —
    and their maker rebate (pair_rebate). ``pnl`` is left 0.0 for the day's own figure, which has other days' records' late changes
    in it (Ledger.day_pnl, file_day_pnl)."""
    line = {"settled": 0, "wins": 0, "losses": 0, "ties": 0, "pnl": 0.0, "rebate": 0.0}
    for p in rows:
        x = float(p.get("pnl") or 0) - (sum(x for _, x in late_entries(p)) if p.get("late") else 0.0)
        line["settled"] += 1
        line["wins"] += x > 1e-9
        line["losses"] += x < -1e-9
        line["ties"] += abs(x) <= 1e-9
        line["rebate"] += pair_rebate(p)
    return line


def money_lines(rows: Iterable[dict], days: Iterable[str] = ()) -> dict:
    """1.155.62 (the owner, 01-02, of the control page's and the review page's figures: "改成一致") — records' settled money by the day it
    came in, for the review page's tiles and the control page's bar (core.Bot.real_more, LiveBot.control_money): the file's records
    while no controller holds them (LiveBot.preopen_money; a running one's ledger keeps the same without the walk: Ledger.money).
    ``total``: the settled records (settled_pnl: accounted with a fill — the review's 已结算), how many and their P&L — review's 全部
    line has the same two. ``days``: for each of those Beijing days a line (day_line) of the records accounted on it
    (accounted_day: the day's stop counts by it — the control page's 今日), not of its windows' (review's daily: a window of 23:55
    settled after midnight is yesterday's there), with the day's P&L on file_day_pnl's terms, in its order: a change learned on a
    later day on that day and off the record's own."""
    of_day: dict[str, list] = {str(day): [] for day in days}
    pnl_of = dict.fromkeys(of_day, 0.0)
    settled, total = 0, 0.0
    for p in rows:
        day = p.get("accounted_day")
        if p.get("late"):
            late = late_entries(p)
            if day in pnl_of:
                pnl_of[day] += float(p.get("pnl") or 0) - sum(x for _, x in late)
            for d in {d for d, _ in late if d in pnl_of}:
                pnl_of[d] += sum(x for e, x in late if e == d)
        elif day in pnl_of:
            pnl_of[day] += float(p.get("pnl") or 0)
        x = settled_pnl(p)
        if x is None:
            continue
        settled += 1
        total += x
        if day in of_day:
            of_day[day].append(p)
    return {"total": {"settled": settled, "pnl": total}, "days": {day: {**day_line(held), "pnl": pnl_of[day]} for day, held in of_day.items()}}


def late_entries(row: dict) -> list[tuple[str, float]]:
    """1.154.72: a pair's P&L changes learned on a Beijing day after the one it was accounted on — (day, change) each
    (Controller.late_fill; Ledger.day_pnl counts each on its own day)."""
    out = []
    for entry in row.get("late") or ():
        if isinstance(entry, dict) and entry.get("day"):
            try:
                out.append((str(entry["day"]), float(entry.get("pnl") or 0)))
            except (TypeError, ValueError):
                continue
    return out


def own_lines(settings: Settings) -> str:
    """The status's lines for the cards with settings of their own (core.PREOPEN_OWN; 1.155.17: any card picked, core.preopen_own_table)
    that are quoted: their timing, their ladder."""
    out = ""
    for key, _, name, _ in core.preopen_own_table():
        if key not in settings.markets:  # (a card not picked has nothing of its own: settings.own holds the picked alone)
            continue
        timed = settings.timing(key)
        if timed is not settings:
            out += (f"{name}自己的时间：开场前 {timed.cancel_seconds} 秒撤单、{timed.expiry_seconds} 秒签名到期，{entry_words(timed)}，"
                    + ("挂 24 小时内已发布的全部场次" if timed.ahead_minutes >= 1440 else f"只挂 {timed.ahead_minutes} 分钟内开始的场次") + "\n")
        if ladder := settings.own_of(key).levels:
            out += f"{name}自己的档位：两边各 {'、'.join(f'{core.cents(float(lp))}×{float(ls):g} 份' for lp, ls in ladder)}\n"
    return out


def levels_text(settings: Settings) -> str:
    """The levels as the status and the probe say them: 49.0¢×10 份、48.0¢×20 份 …, and when the deeper ones wait for the start."""
    text = "、".join(f"{core.cents(float(p))}×{float(s):g} 份" for p, s in settings.levels)
    if len(settings.levels) > 1 and settings.deep_ahead_minutes < settings.ahead_minutes:
        text += f"（第 2 档起只挂 {settings.deep_ahead_minutes} 分钟内开始的场次）"
    return text


def entry_words(timed: Settings) -> str:
    """1.155.13: the entry cut-off as the status says it — the one in force (entry_cutoff), and why where Predict's two minutes
    keep it further than PREOPEN_ENTRY_SECONDS (a card's own: timing) says."""
    cutoff = timed.entry_cutoff
    if cutoff == timed.entry_seconds:
        return f"不足 {cutoff} 秒不再新挂"
    return f"不足 {cutoff} 秒不再新挂（设的 {timed.entry_seconds} 秒离签名到期不到 2 分钟，Predict 不收，按签名到期前 {core.PREOPEN_MIN_LIFE_S} 秒算）"


def pair_quote(pair: dict) -> tuple[float, float]:
    """A pair's price and shares a side: its own fields (1.128.0), else read off a signed order (older records)."""
    import live
    if pair.get("price") and pair.get("shares"):
        return float(pair["price"]), float(pair["shares"])
    for order in (pair.get("orders") or {}).values():
        signed, price = signed_of(order.get("body")), body_price(order.get("body"))
        if signed.get("takerAmount") and price:
            return float(D(price) / live.WEI), float(D(str(signed["takerAmount"])) / live.WEI)
    return 0.0, 0.0


def signed_of(body: Any) -> dict:
    """The signed order inside a request body as the ledger keeps it: the legacy one's {"data": {"order": …}}, or the Predict
    protocol's {"order": …} (1.155.38: /v2 does not wrap it in data). {} for any other shape — nothing here may fail on a record's."""
    if not isinstance(body, dict):
        return {}
    data = body.get("data")
    if isinstance(data, dict) and isinstance(data.get("order"), dict):
        return data["order"]
    order = body.get("order")
    return order if isinstance(order, dict) else {}


@functools.lru_cache(maxsize=4096)
def signed_amounts(price: Any, shares: Any) -> tuple[str, str]:
    """1.155.55: (makerAmount, takerAmount) of a bid for ``shares`` at ``price``, as its signature says them (live.limit_amounts) — kept: a
    few dozen levels, asked for each of thousands of resting pairs at every start (differs)."""
    import live
    amounts = live.limit_amounts(True, live.to_wei(price), live.to_wei(shares))
    return str(amounts["maker"]), str(amounts["taker"])


def body_price(body: Any) -> str:
    """The price a request body names, in wei as a string: the legacy one's data.pricePerShare, the Predict protocol's price
    (1.155.38) — "" when it names none."""
    if not isinstance(body, dict):
        return ""
    data = body.get("data")
    price = data.get("pricePerShare") if isinstance(data, dict) else body.get("price")
    return str(price) if price not in (None, "") else ""


def pair_v2(pair: Any) -> bool:
    """1.155.38: a record placed on Predict's new protocol (its orders under /v2: placed, withdrawn and read there)."""
    return isinstance(pair, dict) and str(pair.get("protocol") or "") == core.PREDICT_PROTOCOL


async def read_order(api: Any, order: dict, pair: dict, digest: str | None = None) -> dict | None:
    """An order's own record at Predict by its hash (``digest``: the order's — Predict's answer at the placement first — unless told):
    GET /v2/orders/{hash} for a record on Predict's new protocol (1.155.38: None when Predict knows nothing of it), GET
    /v1/orders/{hash} for the rest, as before (by its id where the record knows one: the legacy client's own)."""
    if digest is None:
        digest = order.get("api_hash") or order["hash"]
        oid = order.get("id", "")
    else:
        oid = ""
    if pair_v2(pair):
        return await api.predict_order(digest)
    return await api.order(oid, digest)


async def remove_one(api: Any, oid: str, pair: dict, wait_s: float | None = None) -> dict:
    """One order withdrawn by its id: POST /v2/orders/remove for a record on Predict's new protocol (1.155.38: its "pending" — accepted,
    not yet confirmed — not taken for removed: the order may still match until the book confirms it; read and withdrawn again on the
    pair's next try), POST /v1/orders/remove for the rest. ``wait_s``: its answer waited for that long (live.REMOVE_WAIT), not live.API_TIMEOUT."""
    import live
    token = live.REMOVE_WAIT.set(wait_s)
    try:
        if pair_v2(pair):
            return await api.remove_predict_orders([str(oid)])
        return await api.remove_orders([oid])
    finally:
        live.REMOVE_WAIT.reset(token)


def merge_removals(results: list[dict]) -> dict:
    """1.155.38: live.remove_in_batches' results for one withdrawal's two protocols as one — the lists joined, the counts summed, the
    longest time, the first reason one stopped early. One result: itself."""
    if len(results) == 1:
        return results[0]
    out: dict = {k: [] for k in ("removed", "noop", "unanswered", "failed", "left", "errors")}
    out.update(requests=0, limited=0, seconds=0.0, biggest=0, halted="")
    for r in results:
        for k in ("removed", "noop", "unanswered", "failed", "left", "errors"):
            out[k] += list(r.get(k) or [])
        out["requests"] += int(r.get("requests") or 0)
        out["limited"] += int(r.get("limited") or 0)
        out["seconds"] = max(out["seconds"], float(r.get("seconds") or 0))
        out["biggest"] = max(out["biggest"], int(r.get("biggest") or 0))
        out["halted"] = out["halted"] or str(r.get("halted") or "")
    return out


def v2_row(row: dict) -> dict:
    """1.155.38: an open order of Predict's new protocol (GET /v2/orders: its OrderState — side BID / ASK, price, amount, amountFilled,
    hash) in the shape the account snapshot reads an open order in (/v1's): the side as the exchange numbers it (0 a bid), the USDT a
    bid stakes as its makerAmount (price × size, as a /v2 bid signs it), its hash. A row that says no figure it can be read by raises."""
    import live
    try:
        price, amount = int(str(row.get("price") or "0")), int(str(row.get("amount") or "0"))
    except (TypeError, ValueError) as error:
        raise core.RemoteError(f"新协议账户订单的价格或数量读不懂（{core.brief_error(repr(row.get('price')), 30)} × {core.brief_error(repr(row.get('amount')), 30)}），暂停新增订单") from error
    bid = str(row.get("side") or "").upper() == "BID"
    worth = price * amount // live.WEI
    return {**row, "order": {"side": 0 if bid else 1, "makerAmount": str(worth if bid else amount), "takerAmount": str(amount if bid else worth),
                             "hash": row.get("hash")}, "protocol": core.PREDICT_PROTOCOL}


def drop_signature(order: dict) -> None:
    """The order's signature out of its saved request, once the request is done with: answered or failed (place_pair's
    send — never before Controller.through is through, which sends the same body once more on this mode's own key when the
    borrowed one refuses it), or never to be sent (not_sent). 1.154.33 (an outside review, R24): the ledger kept every
    order's whole signed request — the signature that makes the order good until its expiry — in the working records and
    the archive alike, for good, and nothing reads it after the request: an order whose answer went missing is looked for
    by its hash, never sent again. The rest of the request stays: resumable and pair_quote read its amounts and price,
    live_known_markets its token."""
    signed = signed_of(order.get("body")) if isinstance(order, dict) else {}
    signed.pop("signature", None)  # (1.155.38: either shape of the request — signed_of)


def unsigned(order: Any) -> Any:
    """1.155.34 (the ninth outside audit, S-06): the order without its request's signature — itself when it carries none."""
    signed = signed_of(order.get("body")) if isinstance(order, dict) else {}
    if "signature" not in signed:
        return order
    body, clean = order["body"], {k: v for k, v in signed.items() if k != "signature"}
    data = body.get("data")
    if isinstance(data, dict) and data.get("order") is signed:
        return {**order, "body": {**body, "data": {**data, "order": clean}}}
    return {**order, "body": {**body, "order": clean}}  # (1.155.38: a Predict-protocol request — not wrapped in data)


def stored(row: dict) -> str:
    """1.155.34 (the ninth outside audit, S-06): a record as the ledger writes it — its orders' signatures left out. The pair was
    saved signed before its requests went out (its hashes on disk first: a crash in between is reconciled by them), and the
    signature stayed in the file (and its WAL) until the answer's save — for good when the process died between the two; nothing
    reads it from disk (an order whose answer went missing is looked for by its hash, never sent again). The record in memory
    keeps it for the request (Controller.through sends the same body once more on the mode's own key)."""
    orders = row.get("orders")
    if isinstance(orders, dict) and any(unsigned(o) is not o for o in orders.values()):
        row = {**row, "orders": {side: unsigned(o) for side, o in orders.items()}}
    text = json.dumps(row, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # 1.155.46: half a character in a text of an answer (JSON's \ud83d without its other half) is none that SQLite takes: the write was
        # refused for good, and tried again beside this mode's withdrawals it ended the mode. In escapes: the same when read back
        text = json.dumps(row)
    return text


def read_rows(path: str) -> list[dict]:
    """The ledger's pairs read while the mode is off (no controller holds the file): every working record, as saved (the
    old finished quotes that filled nothing are in the archive: read_archive)."""
    if path == ":memory:" or not Path(path).exists():
        return []
    conn = sqlite3.connect(path)
    try:
        return [json.loads(body) for (body,) in conn.execute("SELECT body FROM pairs")]
    finally:
        conn.close()


def with_left(rows: list[dict], left: dict[str, str | None]) -> list[dict]:
    """read_rows' records with what their last controller could not write over them (Ledger.left; 1.155.46, P1-001): the file's day
    P&L, fills and resting orders as that controller knew them, until the next one has them (LiveBot.preopen_file_rows)."""
    by_slug = {str(row.get("slug") or ""): row for row in rows}
    for slug, body in left.items():
        if body is None:
            by_slug.pop(slug, None)
        else:
            by_slug[slug] = json.loads(body)
    return list(by_slug.values())


def read_archive(path: str) -> Iterator[dict]:
    """The ledger file's archived records (Ledger.archive_old) while the mode is off, one at a time and never kept: the
    review page counts them so (LiveBot.preopen_review) when it cannot go by their kept counts (ArchiveShare). None in a
    file from before the archive."""
    if path == ":memory:" or not Path(path).exists():
        return
    conn = sqlite3.connect(path)
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive'").fetchone():
            for (body,) in conn.execute("SELECT body FROM archive"):
                yield json.loads(body)
    finally:
        conn.close()


def archive_rows(path: str) -> int:
    """How many records the ledger file's archive holds, while no controller holds the file (a controller's ledger keeps
    the count: archived_count) — one count over the archive's keys, no record read; 0 without a file or before the first
    move. 1.154.53: LiveBot.preopen_review asks before it would read the archive record by record. 1.155.10: with those
    deleted since, their counts kept (purged_rows — as Ledger.archived_count): the review never walks a purged archive."""
    if path == ":memory:" or not Path(path).exists():
        return 0
    conn = sqlite3.connect(path)
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive'").fetchone() is None:
            return 0
        return int(conn.execute("SELECT COUNT(*) FROM archive").fetchone()[0]) + purged_rows(conn)
    finally:
        conn.close()


def archive_file(path: str, now_ms: int) -> int:
    """Ledger.archive_old on the ledger file while no controller holds it (the mode off: LiveBot.preopen_tidy) — the
    positions check and the review page read that file's working records whole, twice a minute and six times a build;
    how many records moved. Nothing without a file (none is made). 1.155.10: and the archive's oldest deleted, their counts
    kept (Ledger.purge_archive, a pass's time at most), as a running controller does every PURGE_EVERY_MS."""
    if path == ":memory:" or not Path(path).exists():
        return 0
    ledger = Ledger(path)
    try:
        moved = ledger.archive_old(now_ms)
        try:
            ledger.purge_archive(now_ms)
        except Exception as error:  # (as the move's own failure, said where it is caught; the records stay where they are)
            LOG.warning("开盘前预挂归档明细清理失败：%s", core.clean_error(error) or type(error).__name__)
        return moved
    finally:
        ledger.close()


def level_name(price: float, shares: float) -> str:
    """A price level as the review's tables name it: 49¢×10."""
    return f"{price * 100:g}¢×{shares:g}"


# (the records a running controller's ledger holds: key -> record; id(a record) -> (that record, its quote_of)) while one build of
# the review page runs (quotes_kept), else None
QUOTES_KEPT: tuple[dict, dict] | None = None


# --- 1.155.25: the review's figures a slice at a time — main's Steps, pause and paced (its own tables are stepped the same way)
pause, paced, Paced, Steps, StepsDropped = core.pause, core.paced, core.Paced, core.Steps, core.StepsDropped


@contextlib.contextmanager
def quotes_kept(owned: dict | None = None, held: tuple[dict, dict] | None = None) -> Any:
    """For the length of one build of the review page's data (1.154.26): each record's quote_of made once. A build asks for
    every record's four times — the review's tables, 按市场, the EV bets, the daily summary — and with 39,000 records that was
    a third of the seconds the build held the event loop. A build runs in one piece on that loop, so no record changes
    under it; nothing is kept beyond it. (Nobody writes into a quote: they are read.)

    Only the records ``owned`` holds — a running controller's ledger, key -> record: they live on anyway. A record read off a
    file for this build alone (the archive, the working file while no controller runs: new objects at every read) is made
    and let go as it always was: kept until the build's end, tens of thousands of them stayed in memory together (the
    review of this version measured 600 MB more, and the build twice as long, at 60,000 archived records — at every
    start's first build)."""
    global QUOTES_KEPT
    outer = QUOTES_KEPT
    # (1.155.25: ``held`` — the quotes a stepped build made so far, gone on with at each of its slices and at the build itself)
    QUOTES_KEPT = held if held is not None else outer if outer is not None else (owned if isinstance(owned, dict) else {}, {})
    try:
        yield
    finally:
        QUOTES_KEPT = outer


def quote_of(pair: dict) -> dict:
    """One record as the review counts it: a window, an attempt, two sides at one price; settled = accounted with a fill
    (the official result priced it), pending = a fill the result has not priced yet, withdrawn = accounted with none."""
    pause()  # (1.155.25: every walk of the review's asks here once a record — where a stepped build lets the loop in)
    kept = QUOTES_KEPT
    if kept is None or kept[0].get(pair.get("slug")) is not pair:  # (no build under way, or not one of the ledger's own: quotes_kept)
        return quote_made(pair)
    held = kept[1].get(id(pair))
    if held is None or held[0] is not pair:
        held = kept[1][id(pair)] = (pair, quote_made(pair))
    return held[1]


def fill_trail(order: dict) -> list[tuple[int, float]]:
    """An order's fill as the bot saw it come in (1.154.82), the earliest first: (ms, the shares filled by then) — its kept
    increments (fills_seen: apply_fill), else its first fill's moment (fill_ms) with every share: all an order filled before
    1.154.82 kept, its later increments untimed; [] without a fill or a moment."""
    filled = float(order.get("filled") or 0)
    if filled <= 0:
        return []
    trail = [(int(x[0]), float(x[1])) for x in order.get("fills_seen") or [] if isinstance(x, (list, tuple)) and len(x) == 2 and x[0]]
    if not trail and order.get("fill_ms"):
        trail = [(int(order["fill_ms"]), filled)]
    return trail


# 1.155.20 (the owner, 12-10: "加上个返佣预估"): Predict's maker rebate (docs.predict.fun, Maker Rebates) — the maker of a fill on an
# eligible market is paid a share of the fee its taker paid on that fill, in the fill's own transaction, nothing to claim: UP/DOWN
# 25%, Crypto 25% (Finance, Politics, Tech, Economics, Culture, Weather 30%). Every market this mode quotes is an up/down one. A
# taker pays rate × min(p, 1 − p) a share (core.taker_fee): the taker of a pre-open fill buys the other side at 1 − p (nearly
# always: 7,596 of 7,652 fills) or sells ours at p — min(p, 1 − p) either way. Checked on the owner's account over the windows of
# 12-04 to 12-10 (Predict's match events, every taker's own fee): the takers' fees on this mode's fills $1,853.60, a quarter
# $463.40; this estimate from the records alone $465.30. Paid mostly in the taker's shares — the other side's, $1 a share if that
# side wins: $445.47 of it came to money. Predict calls the program a trial it may change or end: MAKER_REBATE_SHARE then.
MAKER_REBATE_SHARE = 0.25
REBATE_FEE_BPS = 200  # the taker rate where a record's order does not say it (an order whose request was not kept): the up/down markets', 12-10


def order_fee_bps(order: dict | None) -> int:
    """The taker rate a record's order was signed with (feeRateBps: the market's own, what its takers pay), REBATE_FEE_BPS where
    the order says none."""
    signed = signed_of((order or {}).get("body"))
    try:
        bps = int(signed["feeRateBps"] if signed.get("feeRateBps") is not None else (order or {}).get("fee_bps"))  # (1.155.38: /v2 signs no fee)
    except (TypeError, ValueError):
        return REBATE_FEE_BPS
    return bps if 0 <= bps <= 1000 else REBATE_FEE_BPS


def maker_rebate(price: float, shares: float, bps: int) -> float:
    """What a resting buy at ``price`` that ``shares`` filled is paid back: MAKER_REBATE_SHARE of its takers' fee, in USDT at the fill."""
    return MAKER_REBATE_SHARE * core.taker_fee(price, bps) * shares if shares > 0 else 0.0


def pair_rebate(pair: dict) -> float:
    """A record's maker rebate, both sides (quote_made's ``rebate``), without making its whole quote."""
    price, _ = pair_quote(pair)
    orders = pair.get("orders") or {}
    return sum(maker_rebate(price, float((orders.get(side) or {}).get("filled") or 0), order_fee_bps(orders.get(side))) for side in ("up", "down"))


def quote_made(pair: dict) -> dict:
    price, shares = pair_quote(pair)
    orders = pair.get("orders") or {}
    filled = {side: float((orders.get(side) or {}).get("filled") or 0) for side in ("up", "down")}
    rebate = {side: maker_rebate(price, filled[side], order_fee_bps(orders.get(side))) for side in ("up", "down")}  # 1.155.20
    total = filled["up"] + filled["down"]
    accounted = bool(pair.get("accounted"))
    result = pair.get("result") if pair.get("result") in {"up", "down", "split"} else ""
    if not result and accounted and total > 0 and (filled["up"] > 0) != (filled["down"] > 0):
        # a record settled before 1.128.0 (no result kept): one side filled, so its payout — pnl / filled + price — says
        side = "up" if filled["up"] > 0 else "down"
        payout = float(pair.get("pnl") or 0) / filled[side] + price
        if abs(payout - 0.5) < 0.01:
            result = "split"
        elif abs(payout - 1) < 0.01 or abs(payout) < 0.01:
            result = side if abs(payout - 1) < 0.01 else ("down" if side == "up" else "up")
    payout = {"up": 1.0, "down": 0.0, "split": 0.5}.get(result)
    start = int(pair.get("start_ms") or 0)
    at = dt.datetime.fromtimestamp(start / 1000, core.BEIJING)
    seen = [int(o["fill_ms"]) for o in orders.values() if o.get("fill_ms") and float(o.get("filled") or 0) > 0]  # 1.151.0: when each fill was first seen
    cancel_at = min([int(pair[k]) for k in ("cancel_ms", "cancel_sent_ms") if pair.get(k)], default=0)  # the cancel due, or sent before it (a withdrawal)
    return {"window": window_of(pair), "key": str(pair.get("key") or ""), "card": str(pair.get("name") or pair.get("key") or "").rsplit(" ", 1)[0],
            "name": str(pair.get("name") or window_of(pair)), "day": at.strftime("%m-%d"), "date": at.date().isoformat(), "hour": at.hour, "start_ms": start,
            "level_name": level_name(price, shares),
            "active": pair.get("phase") == "active", "accounted": accounted, "filled": total, "filled_up": filled["up"], "filled_down": filled["down"],
            "sent": {side: side in orders and orders[side].get("state") not in NEVER_PLACED for side in ("up", "down")},
            "price": price, "shares": shares, "volume": total * price, "settled": accounted and total > 0, "pending": total > 0 and not accounted,
            "pnl": float(pair.get("pnl") or 0) if accounted and total > 0 else None, "result": result,
            "side_pnl": {side: ((payout if side == "up" else 1 - payout) - price) * filled[side] if payout is not None else None for side in ("up", "down")},
            "rebate": rebate["up"] + rebate["down"], "side_rebate": rebate,  # 1.155.20: the maker rebate its fills were paid (maker_rebate)
            "attempt": int(pair.get("attempt") or 0),
            "lead_min": (start - int(pair["created_ms"])) / 60_000 if pair.get("created_ms") else None,
            "fill_lead_min": (start - min(seen)) / 60_000 if seen else None,  # the first fill seen, this long before the start (negative: read after it)
            # 1.154.82 (an outside audit, 11-28), cancel_study's: each filled side's fill as it was seen (fill_trail), and how long
            # before the start the record's own cancel went out (or was due)
            "fill_seen": {side: fill_trail(orders[side]) for side in ("up", "down") if filled[side] > 0},
            "cancel_lead_s": (start - cancel_at) / 1000 if cancel_at else None,
            "cancel_s": (int(pair["cancel_done_ms"]) - int(pair["cancel_sent_ms"])) / 1000 if pair.get("cancel_sent_ms") and pair.get("cancel_done_ms") else None,
            "status": ("挂着" if pair.get("phase") == "active" else "已结算" if accounted and total > 0 else "已撤" if accounted
                       else "待结算" if total > 0 else "撤单中")}


def review_summary(name: str, qs: list[dict]) -> dict:
    """A line of the review's tables over the records ``qs`` (quote_of). ``filled_windows`` counts the records with a fill (a
    level of a window a record: the name is older than the levels); ``windows_filled`` (1.154.82) the windows with one — what
    a fill rate over ``windows`` wants: 周末数据's went past 100% (an outside audit, 11-28: three levels of one window filled,
    three).
    1.155.59 (an outside check, 12-31): so with the others — ``resting``, ``pending``, ``settled``, ``wins``, ``losses``, ``ties`` count records;
    ``windows_resting``, ``_pending``, ``_settled`` the windows that have one such, ``_won``, ``_lost``, ``_tied`` the settled ones by what all of
    a window's settled records made together. The page said the records' as 场: two levels of a window filled, 已结算 2 场, and 平均每场
    halved."""
    return summary_row(name, line_terms(qs))


def line_terms(qs: Iterable[dict]) -> LineSum:
    """The records ``qs`` (quote_of) of a line — whole windows of one group — as sums: review_summary's and ev_line's."""
    pause()
    records = resting = with_fill = pending = settled = wins = losses = ties = withdrawn = 0
    filled = volume = pnl = rebate = pending_cost = 0.0
    windows, got, rest, wait = set(), set(), set(), set()
    nets: dict[str, dict] = {}
    for q in paced(qs):
        records += 1
        windows.add(q["window"])
        if q["active"]:
            resting += 1
            rest.add(q["window"])
        if q["filled"] <= 0:
            withdrawn += q["accounted"]
            continue
        got.add(q["window"])
        with_fill += 1
        filled += q["filled"]
        volume += q["volume"]
        if q["pending"]:
            pending += 1
            pending_cost += q["volume"]
            wait.add(q["window"])
        if not q["settled"]:
            continue
        x, price = q["pnl"], q["price"]
        settled += 1
        wins += x > 1e-9
        losses += x < -1e-9
        ties += abs(x) <= 1e-9
        pnl += x
        rebate += q["rebate"]  # 1.155.20: the maker rebate on the settled fills, beside their P&L
        w = nets.get(q["window"])
        if w is None:
            w = nets[q["window"]] = {"up": 0.0, "down": 0.0, "cost_up": 0.0, "cost_down": 0.0, "ev": 0.0, "pnl": 0.0, "result": ""}
        w["up"] += q["filled_up"]
        w["down"] += q["filled_down"]
        w["cost_up"] += q["filled_up"] * price
        w["cost_down"] += q["filled_down"] * price
        w["ev"] += (0.5 - price) * q["filled"]
        w["pnl"] += x
        w["result"] = w["result"] or q["result"]
    shares = ev = var = hedged = excess = 0.0
    both = one = won = gained = lost = even = 0
    for w in nets.values():
        gained += w["pnl"] > 1e-9
        lost += w["pnl"] < -1e-9
        even += abs(w["pnl"]) <= 1e-9
        window_split(w)
        shares += w["up"] + w["down"]
        ev += w["ev"]
        var += (w["up"] - w["down"]) ** 2 * 0.25
        if w["up"] > 0 and w["down"] > 0:
            both += 1
            hedged += w["hedged"]
        if w["excess"] > 0 and w["result"] in {"up", "down"}:
            one += 1
            won += w["result"] == w["heavy"]
            excess += w["excess_pnl"]
    return LineSum(records, len(windows), resting, with_fill, len(got), filled, volume, pending, settled, wins, losses, ties, pnl, rebate, pending_cost, withdrawn,
                   shares, ev, var, both, hedged, one, won, excess, len(rest), len(wait), len(nets), gained, lost, even)


def summary_row(name: str, line: LineSum) -> dict:
    """review_summary of the records summed in ``line``."""
    return {"name": name, "records": line.records, "windows": line.windows, "resting": line.resting, "filled_windows": line.filled_windows,
            "windows_filled": line.windows_filled, "filled": round(line.filled, 4), "volume": round(line.volume, 4), "pending": line.pending,
            "settled": line.settled, "wins": line.wins, "losses": line.losses, "ties": line.ties, "pnl": round(line.pnl, 4), "rebate": round(line.rebate, 4),
            "pending_cost": round(line.pending_cost, 4), "withdrawn": line.withdrawn,
            "windows_resting": line.windows_resting, "windows_pending": line.windows_pending, "windows_settled": line.windows_settled,
            "windows_won": line.windows_won, "windows_lost": line.windows_lost, "windows_tied": line.windows_tied}


def summary_shape(r: dict) -> dict:
    """A review_summary row in the daily summary's shape (core.summary_of): the pending fills are its open positions, the
    resting pairs its resting orders; nothing is marked."""
    return {"records": r["records"], "markets": r["windows"], "filled": r["filled"], "volume": r["volume"], "settled": r["settled"],
            "wins": r["wins"], "losses": r["losses"], "ties": r["ties"], "pnl": r["pnl"], "open": r["pending"], "open_cost": r["pending_cost"],
            "resting": r["resting"], "marked": 0, "unrealized": 0.0,
            "rebate": r.get("rebate", 0.0)}  # 1.155.20: the maker rebate on the settled fills (the review page's tiles: Bot.real_more)


def review_side(name: str, side: str, qs: list[dict]) -> dict:
    """One side over the records: the orders sent, those that filled, and what the filled ones made once the result is known."""
    return side_row(name, side_terms(side, qs))


def side_terms(side: str, qs: Iterable[dict]) -> SideSum:
    """review_side's figures as sums."""
    pause()
    records = with_fill = settled = wins = losses = ties = 0
    filled = volume = pnl = rebate = 0.0
    for q in paced(qs):
        if not q["sent"][side]:
            continue
        records += 1
        shares = q[f"filled_{side}"]
        filled += shares
        volume += shares * q["price"]
        if shares <= 0:
            continue
        with_fill += 1
        x = q["side_pnl"][side]
        if x is None:
            continue
        settled += 1
        wins += x > 1e-9
        losses += x < -1e-9
        ties += abs(x) <= 1e-9
        pnl += x
        rebate += q["side_rebate"][side]  # 1.155.20: the settled side's
    return SideSum(records, with_fill, filled, volume, settled, wins, losses, ties, pnl, rebate)


def side_row(name: str, side: SideSum) -> dict:
    """review_side of the orders summed in ``side``."""
    return {"name": name, "records": side.records, "filled_windows": side.filled_windows, "filled": round(side.filled, 4), "volume": round(side.volume, 4),
            "settled": side.settled, "wins": side.wins, "losses": side.losses, "ties": side.ties, "pnl": round(side.pnl, 4), "rebate": round(side.rebate, 4)}


def ev_line(qs: list[dict]) -> dict:
    """What the settled fills of ``qs`` (quote_of) were worth at the order against what they made — the review page's
    预期对实际 by price level (1.154.34; the user: "47 抽 3 个点，期望值盈利跟实际盈利对比"). The mode prices a window a coin
    toss, so a share bought at ``price`` is worth 0.5 − price at the order (47¢: 3¢), as ev_bets and cards_between count it;
    the P&L beside it is review_summary's (the records' own). A window (its re-quotes, and levels when ``qs`` holds several)
    is one toss: its fills netted per side, (Σup − Σdown)² / 4 its variance, as ev_bets — the gap in that σ (``z``). And
    where the gap comes from: ``both`` — the windows both sides of which filled, their pairs hedged (a pair makes 1 − the two
    prices whatever the result); ``one`` — those only one side of which filled, the result up or down: how many the filled
    side won. At a price p it must win more than p of them to make money (47¢: 47%); far fewer is a bid taken by whoever knew
    the direction (card_diag). 1.154.82 (an outside audit, 11-28): a window both sides of which filled unequally is split
    (window_split) — its pairs' P&L under ``both``, its larger side's excess a one-sided bet under ``one`` (won when that side
    won); ``both`` held the whole window's, the excess's loss shown as a hedge's."""
    return ev_row(line_terms(qs))


def ev_row(line: LineSum) -> dict:
    """ev_line of the records summed in ``line``."""
    sigma = math.sqrt(line.var) if line.var > 1e-12 else 0.0
    return {"settled_shares": round(line.settled_shares, 4), "ev": round(line.ev, 4), "sigma": round(sigma, 4),
            "z": round((line.pnl - line.ev) / sigma, 2) if sigma > 0 else None,
            "both": {"windows": line.both, "pnl": round(line.hedged, 4)},
            "one": {"windows": line.one, "won": line.won, "pnl": round(line.excess_pnl, 4)}}


def has_fill(pair: dict) -> bool:
    """Whether a record holds a fill at all, counted as quote_made counts it (its ``filled`` > 0), without making the quote.
    1.155.15 (the owner's /diag, 12-09 00:27: "主循环最长卡 1602 ms：preopen.quote_made ← quote_of ← ev_bets"): the hourly EV check
    (core.Bot.sim_ev_check, on the event loop, outside a build of the review page: no quote is kept there, quotes_kept) made
    every record's quote, twice — ev_bets, then ev_pending — to use the few in a hundred that had filled: 0.9 s at 60,000
    records where measured, 1.6 s where the bot runs, and nothing placed or withdrawn meanwhile (a cancel due 2 s before a
    window's start waits it out). Both want the records with a fill alone: the others are left out before their quote is made
    (60 ms at 60,000) — the bets and the pending windows the very same."""
    orders = pair.get("orders") or {}
    return float((orders.get("up") or {}).get("filled") or 0) + float((orders.get("down") or {}).get("filled") or 0) > 0


def rests_or_filled(pair: dict) -> bool:
    """1.155.56: whether a record still stands for its price in its round: it rests, its withdrawal is not read to its end, or it has a fill."""
    return pair["phase"] == "active" or not pair.get("accounted") or has_fill(pair)


def one_sided(pair: dict) -> bool:
    """Whether a pair rests on with one leg alone: the other ended with a fill (1.155.10), or was withdrawn by itself as BTC ran to its side
    (1.155.53: Controller.check_surge) — and this one open with an id. A start leaves it as it is, whatever the settings say now (differs)."""
    legs = list(pair["orders"].values())
    ended = [o["state"] in {"final", "removed"} and (float(o.get("filled") or 0) > 0 or bool(o.get("pulled"))) for o in legs]
    return any(ended) and not all(ended) and all(gone or (o["state"] == "open" and bool(o.get("id"))) for gone, o in zip(ended, legs))


def ev_bets(rows: Any) -> list[dict]:
    """The mode's settled fills as bets for the review page's 模型 EV 对实际盈亏 (core.sim_ev_timeline, 1.140.0): each accounted
    pair (one window) is one bet at the pair's price over its filled sides — EV = (0.5 − price) × the shares filled, P&L the
    filled sides' own (side_pnl) summed, the variance that of the unhedged part: (filled_up − filled_down)² / 4.
    1.150.x: the window's two sides settle on the same coin flip X, so the pair pays filled_up · X + filled_down · (1 − X) − cost
    and only the difference of the fills is at risk; a window filled alike on both sides is a near-certain payoff. Counted as two
    independent flips (filled² / 4 each, as before) it added variance it does not have — σ grew, z was pulled to 0 and the 激进
    verdict (and the hourly "模型把优势看高了" notice) could be hidden behind the hedged windows; it also counted the window twice
    toward EV_MIN_BETS. A one-sided window keeps core.ev_bet's filled² / 4. A pair without a sent order, an unsettled one or a
    side whose result is not kept is no bet (a window none of whose filled sides is kept is skipped).
    1.150.0: one bet per WINDOW, not per record. With PREOPEN_LEVELS a window is several records (record_key <window>#<level>)
    and a re-quote leaves superseded ones ('@<attempt>'), all on the same market and settled by the same coin flip X, so the
    window pays Σup · X + Σdown · (1 − X) − cost: one sample of variance (Σup − Σdown)² / 4. Netted per record only, a window
    filled Up on one level and Down on another still got the phantom variance (and the double count toward EV_MIN_BETS) the
    note above removed, and levels filled on the same side were taken for independent flips (2 × 100 instead of 400): σ too
    small and the window counted twice. Grouped by window_of the effect on σ goes both ways — hedged levels lose the variance
    they do not have (激进 sooner), same-side levels gain their true correlation and count once (激进 later) — both the true
    statistics under the model's own p = 0.5. The bet's price is the share-weighted average (display only)."""
    if isinstance(rows, Sheet):  # (1.155.58: a build of the review's — the windows of a shift together)
        return [bet for _, card in rows.span() for bet in card.bets]
    return bets_of((pair, quote_of(pair)) for pair in paced(rows)  # (not settled — accounted with a fill — said without making the quote: has_fill)
                   if any(o.get("state") not in NEVER_PLACED for o in (pair.get("orders") or {}).values()) and pair.get("accounted") and has_fill(pair))


def bets_of(quoted: Iterable[tuple[dict, dict]]) -> list[dict]:
    """ev_bets over records with their figures (quote_of)."""
    windows: dict[str, dict] = {}
    for pair, q in quoted:
        if not q["settled"]:
            continue
        kept = {side: (q[f"filled_{side}"], q["side_pnl"][side]) for side in ("up", "down")
                if q[f"filled_{side}"] > 0 and q["side_pnl"][side] is not None}
        if not kept:
            continue
        w = windows.setdefault(q["window"], {"q": q, "up": 0.0, "down": 0.0, "ev": 0.0, "pnl": 0.0, "cost": 0.0, "mid": pair.get("market_id")})
        for side, (f, x) in kept.items():
            w[side] += f
            w["ev"] += (0.5 - q["price"]) * f
            w["pnl"] += x
            w["cost"] += q["price"] * f
    out = []
    for w in paced(windows.values()):
        filled = w["up"] + w["down"]
        # 1.154.73: the window's market its event (core.EvSpread: a model-trader record on the same market settles with it), the
        # side it leans to its direction
        bet = core.ev_bet(w["q"]["start_ms"], "预挂", w["q"]["card"], w["cost"] / filled, filled, 0.5, w["ev"], w["pnl"],
                          core.ev_event(w["mid"], f"preopen:{w['q']['window']}"), 1 if w["up"] >= w["down"] else -1)
        bet["var"] = (w["up"] - w["down"]) ** 2 * 0.25  # the unhedged part; a one-sided window keeps core.ev_bet's filled² / 4
        out.append(bet)
    return out


def ev_pending(rows: Any) -> list[dict]:
    """The windows with a fill the official result has not priced yet (quote_of: pending), one entry a window — what the review
    page's 模型 EV 对实际盈亏 says it left out (1.155.0, after the owner's screenshot: "另有 1 场有成交还没结算，没算在内")."""
    if isinstance(rows, Sheet):
        return [wait for _, card in rows.span() for wait in card.waits]
    return waits_of((pair, quote_of(pair)) for pair in paced(rows)  # (not pending — a fill, not accounted — said without making the quote: has_fill)
                    if any(o.get("state") not in NEVER_PLACED for o in (pair.get("orders") or {}).values()) and not pair.get("accounted") and has_fill(pair))


def waits_of(quoted: Iterable[tuple[dict, dict]]) -> list[dict]:
    """ev_pending over records with their figures (quote_of)."""
    out: dict[str, dict] = {}
    for pair, q in quoted:
        if q["pending"] and q["window"] not in out and q.get("start_ms"):
            day = dt.datetime.fromtimestamp(int(q["start_ms"]) / 1000, core.BEIJING).date().isoformat()
            # 1.155.10 (outside audits, 12-04: B P2-03(4)): keyed as ev_bets and the model trader's bets key an event (its market,
            # core.ev_event) — "window:<slug>" against their "id:<market>" counted a market both strategies hold as two
            out[q["window"]] = {"at": int(q["start_ms"]), "day": day, "event": core.ev_event(pair.get("market_id"), f"preopen:{q['window']}")}
    return list(out.values())


def day_names(dates: Iterable[str], today: str) -> list[tuple[str, str]]:
    """The review's days (ISO dates), the latest first, each with its name: MM-DD — and the year before it for those of another year than
    ``today``'s, once the days reach over a year (1.155.59): 12-30 may then be any of two."""
    days = sorted(dates, reverse=True)
    long = bool(days) and (dt.date.fromisoformat(days[0]) - dt.date.fromisoformat(days[-1])).days >= 365
    return [(day, day if long and day[:4] != today[:4] else day[5:]) for day in days]


def review(rows: Iterable[dict], now_ms: int, old: ArchiveShare | None = None) -> dict:
    """The review page's 开盘前预挂 section (journal.json analysis.preopen): what this mode's quotes made — the totals, by the
    window's day, card, start hour (Beijing) and side, and the windows that filled, newest first. A record is a pair
    (one window, one attempt) at least one order of which was sent; a window's two sides are two bets at the pair's price.
    ``rows`` are walked once (the archived records come one at a time: LiveBot.preopen_review). ``old``: the archived
    records counted in by their kept counts instead (ArchiveShare — one read for these ``rows`` that fits ``now_ms``):
    every figure, and the order of the lines, as if the archived records themselves followed ``rows``."""
    sheet = sheet_of(rows)
    spanned = sheet.span()
    today = dt.datetime.fromtimestamp(now_ms / 1000, core.BEIJING).date().isoformat()  # the daily summary takes today's and earlier windows: tomorrow's resting pairs are no day yet
    dates: dict[str, list[CardShift]] = {}
    cards: dict[str, list[CardShift]] = {}
    weeks: dict[bool, list[CardShift]] = {True: [], False: []}
    for shift, card in spanned:
        dates.setdefault(shift.date, []).append(card)
        cards.setdefault(card.card, []).append(card)
        weeks[shift.weekend].append(card)
    pause()
    levels = gathered(LineSum, [card.levels for _, card in spanned])
    many = len(cards.keys() | set(old.lines["card"] if old is not None else ())) > 1
    hours = gathered(LineSum, [{(card.card if many else "", hour): line for hour, line in card.hours.items()} for _, card in spanned])
    if old is not None:  # the lines only archived records are on: no record of ``rows``, the archive's counts alone
        for kind, lines in (("date", dates), ("card", cards)):
            for key in old.lines[kind]:
                lines.setdefault(key, [])
        for key in old.lines["level"]:
            levels.setdefault(key, LineSum())
        for card, hour in old.lines["hour"]:
            hours.setdefault((card if many else "", hour), LineSum())
    only = "" if many else next(iter(cards), "")  # the one card there is, whose hours stand without its name
    both = sheet.both(spanned, old, ("all", "date", "card", "level", "hour", "week"))

    def summary(name: str, line: LineSum, kind: str, key: Any) -> dict:
        r = summary_row(name, line)
        return old.counted(r, kind, key, both) if old is not None else r

    def total_of(held: list[CardShift]) -> LineSum:
        return folded(LineSum, [card.total for card in held])

    def side_line(name: str, i: int, side: str) -> dict:
        r = side_row(name, folded(SideSum, [card.sides[i] for _, card in spanned]))
        return old.sided(r, side) if old is not None else r

    def size(card: str) -> int:  # the card's records (the archived ones too)
        return sum(held.total.records for held in cards[card]) + (old.lines["card"][card].records if old is not None and card in old.lines["card"] else 0)
    every = total_of([card for _, card in spanned])

    def level(k: tuple[float, float]) -> dict:  # 1.154.34: a level's line with its 预期对实际 (ev_line; the archive adds no fill to it)
        return {**summary(level_name(*k), levels[k], "level", k), "price": k[0], "size": k[1], **ev_row(levels[k])}
    return {"total": summary("全部", every, "all", ""),
            "ev": ev_row(every),  # 1.154.34: the whole mode's 预期对实际 (a window's levels one toss)
            "daily": {"days": {date: summary_shape(summary(date, total_of(dates[date]), "date", date)) for date in sorted(dates) if date <= today},
                      "total": summary_shape(summary("全部", total_of([card for shift, card in spanned if shift.date <= today]), "all", ""))},  # the daily summary's share (core.merge_preopen_summary)
            "resting_usd": round(sum(card.usd for _, card in spanned), 4),
            # 1.155.55: each with its whole date (the page's table sorts by it: MM-DD alone puts 01-01 before 12-31 of the year before). 1.155.59 (an
            # outside check, 12-31): ...and a line a date — 12-30 of two years was one line, a loss of the one laid against a gain of the other
            "days": [{**summary(name, total_of(dates[date]), "date", date), "date": date} for date, name in day_names(dates, today)],
            "cards": [summary(card, total_of(cards[card]), "card", card) for card in sorted(cards, key=lambda c: (-size(c), c))],
            "levels": [level(k) for k in sorted(levels, reverse=True)],  # the highest bid first
            "hours": [summary(f"{card} {hour:02d} 时开始".strip(), hours[(card, hour)], "hour", (card if many else only, hour)) for card, hour in sorted(hours)],
            "sides": [side_line(name, i, side) for i, (side, name) in enumerate((("up", "涨"), ("down", "跌")))],
            # 1.139.2: the weekend's windows against the weekdays' — the weekend as PREOPEN_WEEKEND draws it (on_weekend)
            "weekly": [summary(f"周末（周六 00:00 到周一 {WEEKEND_END_HOUR:02d}:00）", total_of(weeks[True]), "week", True),
                       summary("工作日", total_of(weeks[False]), "week", False)],
            "recent": sheet.recent(spanned, 60)}


# --- 1.154.80: the review page's 周末数据 — the weekend's windows, weekend by weekend, by level, card, stretch of hours ------------
WEEKEND_SLOTS = ((0, 8, "周六 00:00–08:00", "美东周五下午到收盘后"), (8, 20, "周六 08:00–20:00", "亚洲、欧洲的周六白天"),
                 (20, 32, "周六 20:00–周日 08:00", "美东周六白天到夜里"), (32, 44, "周日 08:00–20:00", "亚洲、欧洲的周日白天"),
                 (44, 48, "周日 20:00–周一 00:00", "美东周日上午"), (48, 56, "周一 00:00–08:00", "美东周日下午到晚上，CME 周日 18:00 ET 重开"))
WEEKEND_RECENT = 60  # the filled weekend windows listed, the newest first


def weekend_hour(ms: int) -> int | None:
    """The hours from the weekend's Saturday 00:00 (Beijing) to the moment, 0 to 55 (Monday WEEKEND_END_HOUR); None on a weekday."""
    if not on_weekend(ms):
        return None
    at = dt.datetime.fromtimestamp(ms / 1000, core.BEIJING)
    return ((at.weekday() - 5) % 7) * 24 + at.hour


def weekend_of(ms: int) -> str:
    """The weekend a moment falls in, by its Saturday's Beijing date (ISO) — Monday's first hours go with the Saturday before; ""
    on a weekday."""
    hour = weekend_hour(ms)
    if hour is None:
        return ""
    return (dt.datetime.fromtimestamp(ms / 1000, core.BEIJING).date() - dt.timedelta(days=hour // 24)).isoformat()


def weekend_label(sat: str) -> str:
    """A weekend by its Saturday (ISO): 11-21 周末（周六 00:00 – 11-23 周一 08:00）."""
    d = dt.date.fromisoformat(sat)
    return f"{d:%m-%d} 周末（周六 00:00 – {d + dt.timedelta(days=2):%m-%d} 周一 {WEEKEND_END_HOUR:02d}:00）"


def week_line(name: str, qs: list[dict]) -> dict:
    """One line of the weekend review over the quotes ``qs`` (quote_of): review_summary's figures with ev_line's 预期对实际 — a
    window (its levels and re-quotes) one coin toss — and the price paid on average (where a one-sided window breaks even)."""
    return week_row(name, line_terms(qs))


def week_row(name: str, line: LineSum) -> dict:
    """week_line of the records summed in ``line``."""
    r = summary_row(name, line)
    return {**r, **ev_row(line), "avg_price": round(r["volume"] / r["filled"], 4) if r["filled"] else None}


def weekend_review(rows: Iterable[dict], first: str, last: str, old: ArchiveShare | None = None, since_ms: int = 0,
                   scope: str = "crypto") -> dict:
    """The review page's 周末数据 for the pre-open mode (1.154.80; journal.json?weekend=1): the windows starting on the Beijing
    dates ``first``..``last`` (ISO) — from ``since_ms`` on (a version's first run) — of the round-the-clock cards (``scope``
    "crypto", the default) or of every card ("all": the US stocks' Friday afternoons, gold's and oil's Friday close and Monday
    reopen fall in the Beijing weekend too). The weekend as PREOPEN_WEEKEND draws it (on_weekend: Saturday 00:00 to Monday
    WEEKEND_END_HOUR), each one named by its Saturday (weekend_of).

    compare — the weekend's windows against the weekdays' of the same span; weekends — one line a weekend, the newest first,
    with its cards' and stretches' brief lines; levels — the weekend's by price level; cards — by card as 按市场 shows them
    (cards_between: luck, card_diag); slots / hours — by stretch of the weekend (WEEKEND_SLOTS) and by its hour (0–55); lead —
    by how long before the start the first fill was seen; recent — the filled windows, the newest first.

    ``old``: the archived records (finished quotes that filled nothing, moved out two days on) counted in by their kept counts —
    records and windows, on the lines that are counted by date: compare, weekends, cards (the card's on each date), levels (with
    scope "all" alone: a level's are not kept by card). Kept by date, Monday's go with the weekdays (date_week)."""
    sheet = sheet_of(rows)
    # 1.154.82: a weekend's Monday hours with its Sunday (in_span) — not the weekend before's at the span's first Monday
    spanned = sheet.span(first, last, since_ms, None, scope_keep(scope))
    weekend = [x for x in spanned if x[0].weekend]
    archived = archived_days(old, first, last, since_ms, "", scope)
    # 1.154.82: the archive's windows of a date less those a working record of either line holds — a Monday's first hours' window
    # (a level filled: the weekend's) archived its other levels on that Monday, the weekdays' date: one window, counted in both
    both = sheet.both(spanned, old, ("cdate",)) if archived else {}
    total_of = lambda held: folded(LineSum, [card.total for _, card in held])

    def counted(line: dict, dates: Any) -> dict:  # the archive's card-and-date lines of the dates a line takes
        for card in archived:
            for date in archived[card]:
                if dates(date):
                    line = old.counted(line, "cdate", (card, date), both)
        return line

    def brief(name: str, line: LineSum) -> dict:  # a weekend's card or stretch: what filled and what it made
        r = week_row(name, line)
        return {k: r[k] for k in ("name", "records", "windows", "filled_windows", "windows_filled", "filled", "volume", "settled", "settled_shares",
                                  "pnl", "rebate", "ev", "sigma", "z", "both", "one", "avg_price")}  # (1.155.20: rebate — wkTable's column)

    def by_hour(held: list[tuple[Shift, CardShift]]) -> dict[int, LineSum]:  # by the weekend's hours (weekend_hour)
        return gathered(LineSum, [{shift.weekend_hour + hour - shift.hour: line for hour, line in card.hours.items()} for shift, card in held])
    slot = lambda hours, lo, hi: folded(LineSum, [line for hour, line in hours.items() if lo <= hour < hi])
    on_date = lambda date: date_week(date, "weekend")
    compare = [counted(week_row(f"周末（周六 00:00 到周一 {WEEKEND_END_HOUR:02d}:00）", total_of(weekend)), on_date),
               counted(week_row("工作日", total_of([x for x in spanned if not x[0].weekend])), lambda date: not on_date(date))]
    by_weekend: dict[str, list[tuple[Shift, CardShift]]] = {}
    for x in weekend:
        by_weekend.setdefault(x[0].sat, []).append(x)
    for date in {date for dates in archived.values() for date in dates if on_date(date)}:  # a weekend whose records were all archived: its counts alone
        d = dt.date.fromisoformat(date)
        by_weekend.setdefault((d - dt.timedelta(days=d.weekday() - 5)).isoformat(), [])
    weekends = []
    for sat in sorted(by_weekend, reverse=True):
        group = by_weekend[sat]
        days = {sat, (dt.date.fromisoformat(sat) + dt.timedelta(days=1)).isoformat()}
        line = counted(week_row(weekend_label(sat), total_of(group)), lambda date, days=days: date in days)
        line["sat"] = sat
        by_card: dict[str, list[LineSum]] = {}
        for _, card in group:
            by_card.setdefault(card.card, []).append(card.total)
        line["cards"] = [brief(card, part) for card in sorted(by_card) if (part := folded(LineSum, by_card[card])).filled_windows]
        hours = by_hour(group)
        line["slots"] = [brief(label, part) for lo, hi, label, _ in WEEKEND_SLOTS if (part := slot(hours, lo, hi)).filled_windows]
        weekends.append(line)
    hourly = by_hour(weekend)
    day_names = ("周六", "周日", "周一")
    held = [card for _, card in weekend]
    luck = core.luck_of([bet for card in held for bet in card.bets])  # the weekend's settled P&L against a coin toss, in σ — and the notes say it in words
    diag = diag_row(held, luck)
    return {"scope": scope, "first": first, "last": last, "since": since_ms, "compare": compare, "weekends": weekends,
            "levels": levels_between(sheet, first, last, old, since_ms, "weekend", scope),
            "cards": cards_between(sheet, first, last, old, since_ms, "weekend", scope),
            "slots": [{**week_row(label, slot(hourly, lo, hi)), "note": note} for lo, hi, label, note in WEEKEND_SLOTS],
            "hours": [week_row(f"{day_names[h // 24]} {h % 24:02d} 时", hourly[h]) for h in sorted(hourly)],
            "lead": diag["lead"], "one": diag["one"], "both": diag["both"], "notes": diag["notes"], "luck": luck,
            "recent": sheet.recent(weekend, WEEKEND_RECENT), "archived": old is not None}


DETAIL_SLOTS = (0, 4, 8, 12, 16, 20)  # /export 预挂's 复盘明细 (1.154.87): 按时段 — every four hours, Beijing time
DETAIL_COSTS = (20, 50, 100, 200, 500)  # ...按每场成交额 — what a window's fills cost ($), these the edges: under $20, $20–50 … $500 and more


def detail_line(name: str, qs: list[dict]) -> dict:
    """A line of /export 预挂's 复盘明细 (1.154.87): week_line's figures over the records ``qs`` (quote_of) — what filled, the settled
    P&L against a coin toss bought at the price, its deviation in σ, the hedged windows and the one-sided ones — with what the
    settled fills cost and the P&L on it (%), the one-sided windows' win rate and the shares still waiting for a result."""
    r = week_line(name, qs)
    cost = sum(q["volume"] for q in qs if q["settled"])
    one = r["one"]
    return {**r, "settled_cost": round(cost, 4), "roi": round(r["pnl"] / cost * 100, 2) if cost > 1e-9 else None,
            "one_rate": round(one["won"] / one["windows"] * 100, 1) if one["windows"] else None,
            "pending_shares": round(sum(q["filled"] for q in qs if q["pending"]), 4)}


def detail_slot(hour: int) -> str:
    """The 4-hour stretch (DETAIL_SLOTS) of a Beijing start hour: 00–04 时."""
    lo = max(h for h in DETAIL_SLOTS if h <= hour)
    return f"{lo:02d}–{lo + 4:02d} 时"


def detail_cost(cost: float) -> str:
    """The bucket (DETAIL_COSTS) of what a window's fills cost."""
    edges = (0, *DETAIL_COSTS)
    for lo, hi in zip(edges, (*DETAIL_COSTS, None)):
        if hi is None or cost < hi:
            return f"${lo} 以上" if hi is None else f"${lo}–{hi}" if lo else f"不到 ${hi}"
    return ""


def detail_tables(qs: Iterable[dict]) -> list[tuple[str, list[dict]]]:
    """/export 预挂's 复盘明细 (1.154.87; the owner: "导出数据……再弄的详细一点 后面方便复盘"): the records ``qs`` (quote_of) that filled,
    as (table, its lines — detail_line) — by card (the most bought first), by start hour (Beijing), by 4-hour stretch, by weekday,
    the weekend (on_weekend: Saturday 00:00 to Monday WEEKEND_END_HOUR) against the weekdays, by level, by what a window's fills
    cost (a large fill may be one taken by whoever knew the direction), each over every card and by card; and day by day (the
    window's Beijing date) with the running total (``running``). A record that filled nothing adds to no figure here."""
    filled = [q for q in qs if q["filled"] > 0]
    weekday = lambda q: core.WEEKDAYS[dt.datetime.fromtimestamp(q["start_ms"] / 1000, core.BEIJING).weekday()]
    week = lambda q: "周末" if on_weekend(q["start_ms"]) else "工作日"
    costs: dict[str, float] = {}
    for q in filled:
        costs[q["window"]] = costs.get(q["window"], 0.0) + q["volume"]
    bucket = lambda q: detail_cost(costs[q["window"]])
    bought: dict[str, float] = {}
    for q in filled:
        bought[q["card"]] = bought.get(q["card"], 0.0) + q["volume"]
    cards = sorted(bought, key=lambda c: (-bought[c], c))
    order = {
        "hour": [f"{h:02d} 时" for h in range(24)], "slot": [detail_slot(h) for h in DETAIL_SLOTS], "weekday": list(core.WEEKDAYS),
        "week": ["周末", "工作日"], "cost": [detail_cost(c) for c in (0, *DETAIL_COSTS)]}

    def lines(of: Any, names: list[str] | None = None, by_card: bool = False) -> list[dict]:
        groups: dict[tuple[str, str], list[dict]] = {}
        for q in filled:
            groups.setdefault((q["card"] if by_card else "", of(q)), []).append(q)
        keys = names if names is not None else sorted({k for _, k in groups})
        return [detail_line(f"{card} · {k}" if card else k, groups[(card, k)]) for card in (cards if by_card else [""]) for k in keys if (card, k) in groups]
    hour = lambda q: f"{q['hour']:02d} 时"
    slot = lambda q: detail_slot(q["hour"])
    levels = [n for n, _ in sorted({(q["level_name"], (-q["price"], q["shares"])) for q in filled}, key=lambda x: x[1])]  # the dearest first
    out = [("按卡", [detail_line(card, [q for q in filled if q["card"] == card]) for card in cards]),
           ("按开始小时", lines(hour, order["hour"])), ("按时段（每 4 小时）", lines(slot, order["slot"])),
           ("按星期几", lines(weekday, order["weekday"])), ("周末对工作日", lines(week, order["week"])),
           ("按每场成交额", lines(bucket, order["cost"])), ("按档位", lines(lambda q: q["level_name"], levels)),
           ("按卡和开始小时", lines(hour, order["hour"], True)), ("按卡和时段", lines(slot, order["slot"], True)),
           ("按卡和星期几", lines(weekday, order["weekday"], True)), ("按卡：周末对工作日", lines(week, order["week"], True)),
           ("按卡和每场成交额", lines(bucket, order["cost"], True)), ("按卡和档位", lines(lambda q: q["level_name"], levels, True))]
    days, running = [], 0.0
    for date in sorted({q["date"] for q in filled}):
        line = detail_line(f"{date} {core.WEEKDAYS[dt.date.fromisoformat(date).weekday()]}", [q for q in filled if q["date"] == date])
        running += line["pnl"]
        days.append({**line, "running": round(running, 4)})
    out.append(("按天（含累计）", days))
    return [(name, rows) for name, rows in out if rows]


def window_lines(qs: Iterable[dict]) -> list[dict]:
    """/export 预挂's 每场 (1.154.87): the records ``qs`` (quote_of) a window each — its levels and re-quotes together, as Predict's
    own list shows a market — the earliest first: the levels quoted and filled, each side's fill and average price, the cost,
    the hedged pairs and the larger side's excess (window_split), which side's fill was seen first, the result, the P&L and a coin
    toss's expectation, how long before the start the first fill was seen."""
    by: dict[str, list[dict]] = {}
    for q in qs:
        by.setdefault(q["window"], []).append(q)
    out = []
    for window, group in by.items():
        up, down = sum(q["filled_up"] for q in group), sum(q["filled_down"] for q in group)
        w = window_split({"up": up, "down": down, "cost_up": sum(q["filled_up"] * q["price"] for q in group),
                          "cost_down": sum(q["filled_down"] * q["price"] for q in group), "pnl": 0.0})
        settled = [q for q in group if q["settled"]]
        pnl = round(sum(q["pnl"] for q in settled), 4) if settled else None
        firsts = {side: min(t[0][0] for q in group if (t := q["fill_seen"].get(side))) for side in ("up", "down")
                  if any(q["fill_seen"].get(side) for q in group)}
        first = ("两边同时" if len(firsts) == 2 and len(set(firsts.values())) == 1 else min(firsts, key=firsts.get)) if firsts else ""
        leads = [q["fill_lead_min"] for q in group if q["fill_lead_min"] is not None]
        cost = w["cost_up"] + w["cost_down"]
        status = ("待结算" if any(q["pending"] for q in group) else "已结算" if settled else "挂着" if any(q["active"] for q in group)
                  else "撤单中" if any(q["status"] == "撤单中" for q in group) else "已撤")
        out.append({"window": window, "card": group[0]["card"], "start_ms": group[0]["start_ms"], "hour": group[0]["hour"],
                    "weekend": on_weekend(group[0]["start_ms"]), "records": len(group), "levels": len({q["level_name"] for q in group}),
                    "levels_filled": len({q["level_name"] for q in group if q["filled"] > 0}), "up": round(up, 4), "down": round(down, 4),
                    "avg_up": round(w["cost_up"] / up, 4) if up > 0 else None, "avg_down": round(w["cost_down"] / down, 4) if down > 0 else None,
                    "cost": round(cost, 4), "both": up > SHARE_EPS and down > SHARE_EPS, "pairs": round(min(up, down), 4),
                    "heavy": w["heavy"] if w["excess"] > 0 else "", "excess": round(w["excess"], 4), "first": first,
                    "result": next((q["result"] for q in group if q["result"]), ""), "pnl": pnl,
                    "rebate": round(sum(q["rebate"] for q in group), 4),  # 1.155.20: what its fills were paid back (maker_rebate), settled or not
                    "roi": round(pnl / sum(q["volume"] for q in settled) * 100, 2) if pnl is not None and sum(q["volume"] for q in settled) > 1e-9 else None,
                    "ev": round(sum((0.5 - q["price"]) * q["filled"] for q in settled), 4) if settled else None,
                    "fill_lead_min": round(max(leads), 1) if leads else None, "status": status})
    return sorted(out, key=lambda r: (r["start_ms"], r["card"], r["window"]))


SLOT_DAYS = ((5, "Sat"), (6, "Sun"))  # /export 周末时段 (1.154.88): the weekend's days as the others' weekend_idle file names them


def slot_lines(rows: Iterable[dict], first: str, last: str, now_ms: int, old: ArchiveShare | None = None) -> tuple[list[dict], dict]:
    """slot_table over the records ``rows`` an order of which went out (quote_of each)."""
    return slot_table([quote_of(p) for p in rows if any(o.get("state") not in NEVER_PLACED for o in (p.get("orders") or {}).values())],
                      first, last, now_ms, old)


def slot_table(quotes: Iterable[dict], first: str, last: str, now_ms: int, old: ArchiveShare | None = None) -> tuple[list[dict], dict]:
    """/export 周末时段 (1.154.88; the owner, with three other traders' weekend_idle_combined.csv: "如何导出我的数据 对比下"): the
    round-the-clock cards' windows (BTC, ETH, BNB: 5- and 15-minute, hourly, daily) by Saturday's and Sunday's Beijing half hours
    over the dates ``first``..``last`` (ISO), as that file counts its traders' — ``avail`` the windows of the cards quoted that day
    (a card's whole day by its schedule, the day it was quoted: a record of it that day, or the archive's count of one), ``part``
    those with a fill, what the fills cost (``usd``), the settled P&L (``pnl``, on ``cost``) — and beside each half hour the
    weekdays' (Monday to Friday, by the calendar as that file has it). Only windows started by ``now_ms``. A line for the cards
    together ("全部加密"), then a card's own, the most bought first. (the lines, {"Sat": days, "Sun": days, "weekday": days})."""
    keep = scope_keep("crypto")
    specs = {c.key: c for c in core.preopen_cards()}
    names: dict[str, str] = {}  # a card's name in the records -> its key (the archive keeps names)
    quoted: set[tuple[str, str]] = set()
    windows: dict[str, dict] = {}
    for q in quotes:  # (the records quoted: quote_of's)
        if q["key"] not in specs or not keep(q["card"]):
            continue
        names[q["card"]] = q["key"]
        if not first <= q["date"] <= last:
            continue
        quoted.add((q["key"], q["date"]))
        if q["filled"] > 0 and q["start_ms"] <= now_ms:
            w = windows.setdefault(q["window"], {"key": q["key"], "start": q["start_ms"], "usd": 0.0, "pnl": 0.0, "cost": 0.0})
            w["usd"] += q["volume"]
            if q["settled"]:
                w["pnl"] += q["pnl"]
                w["cost"] += q["volume"]
    if old is not None:
        quoted |= {(names[card], date) for card, date in old.lines["cdate"] if first <= date <= last and card in names}
    zero = lambda: {"avail": 0, "part": 0, "usd": 0.0, "pnl": 0.0, "cost": 0.0}
    cells: dict[tuple, dict] = {}  # (key, weekday — 5, 6 or "wd", hour, half) -> the figures
    days: dict[str, set] = {"Sat": set(), "Sun": set(), "weekday": set()}
    slot = lambda ms: (lambda at: (at.weekday() if at.weekday() >= 5 else "wd", at.hour, at.minute // 30))(dt.datetime.fromtimestamp(ms / 1000, core.BEIJING))
    for key, date in quoted:
        d = dt.date.fromisoformat(date)
        days["Sat" if d.weekday() == 5 else "Sun" if d.weekday() == 6 else "weekday"].add(date)
        lo = int(dt.datetime(d.year, d.month, d.day, tzinfo=core.BEIJING).timestamp() * 1000)
        hi, spec = min(lo + core.DAY_MS, now_ms + 1), specs[key]
        start = spec.first_start(lo)
        while start < hi:
            if spec.exists(start, frozenset()):
                cells.setdefault((key, *slot(start)), zero())["avail"] += 1
            start = spec.next_start(start)
    for w in windows.values():
        c = cells.setdefault((w["key"], *slot(w["start"])), zero())
        c["part"] += 1
        c["usd"] += w["usd"]
        c["pnl"] += w["pnl"]
        c["cost"] += w["cost"]
    bought: dict[str, float] = {}
    for (key, *_), c in cells.items():
        bought[key] = bought.get(key, 0.0) + c["usd"]
    order = sorted((k for k in bought if any(c["avail"] or c["part"] for (kk, *_), c in cells.items() if kk == k)), key=lambda k: (-bought[k], k))
    out = []
    for card in (None, *order):
        for day, dow in SLOT_DAYS:
            for h in range(24):
                for half in (0, 1):
                    we, wd = zero(), zero()
                    for key in ([card] if card else order):
                        for into, at in ((we, day), (wd, "wd")):
                            c = cells.get((key, at, h, half))
                            if c:
                                for k in into:
                                    into[k] += c[k]
                    out.append({"card": core.tally_name(specs[card]) if card else "全部加密", "dow": dow, "slot": f"{h:02d}:{30 * half:02d}",
                                "weekend": we, "weekday": wd})
    return out, {k: len(v) for k, v in days.items()}


REVIEW_KINDS = ("all", "date", "day", "card", "level", "hour", "week", "cdate", "ldate")  # the review's tables (and 按市场's card by date, 1.151.0; a level by date, 1.154.35), as ArchiveShare keeps the archive's lines of each
# (1.155.59: no table goes by "day", MM-DD, any more — it goes on being counted: counts kept in the file for other kinds than these are thrown away, and
# with them those of the archived records deleted since, purge_archive)


def review_lines(q: dict) -> tuple:
    """The lines of the review's tables a quote is counted on, as (kind, key) — one of each of REVIEW_KINDS: the total, its
    window's date (the daily summary) and day, its card, its level, its card's start hour, the weekend or the week, its card on
    its date (按市场 over a range of days, 1.151.0), its level on its date (预挂按价格档位 over those days, 1.154.35)."""
    return (("all", ""), ("date", q["date"]), ("day", q["day"]), ("card", q["card"]), ("level", (q["price"], q["shares"])),
            ("hour", (q["card"], q["hour"])), ("week", on_weekend(q["start_ms"])), ("cdate", (q["card"], q["date"])),
            ("ldate", ((q["price"], q["shares"]), q["date"])))


# --- 1.155.58: the review's figures, summed once a shift ------------------------------------------------------------------------
# (the owner, 12-31: "打开复盘页面 感觉不流畅 深度体验一遍 优化下") Every build of the page went through every record again for each of its tables: 3.4 s
# of the bot's one thread at 47,000 records where measured, 12 to 23 s by the clock between the event loop's other work, and a tap on 昨天 or
# 7 天 waited 10 to 13 s for its own — though all but the last hours of those records have stood still since their day was over. Each figure
# of those tables is a sum over windows. So the records of one card whose windows start in the same eight hours are summed once
# (CardShift), kept beside the ledger (Ledger.shifts) until one of them changes (Ledger.touched), and a table adds up the sums of the days
# it shows. Eight hours: they begin at 00, 08 and 16 o'clock in Beijing, so a shift is of one date, and whole of the weekend or of the week
# (its Monday's first eight hours are the weekend's: WEEKEND_END_HOUR); and what still moves is a shift or two, not a day of 17,000 records.
SHIFT_MS = 8 * 3_600_000


class Shift(NamedTuple):
    """Eight hours the review's sums are kept by (shift_of), as Beijing's calendar names them."""
    start_ms: int
    date: str           # its Beijing date (ISO)...
    day: str            # ...as the tables write it, MM-DD
    hour: int           # its first hour: 0, 8 or 16
    weekend: bool       # on_weekend
    sat: str            # its weekend's Saturday (weekend_of), "" on a weekday
    weekend_hour: int   # the hours from that Saturday 00:00 to its first (weekend_hour), -1 on a weekday


@functools.lru_cache(maxsize=4096)
def shift_of(number: int) -> Shift:
    """The shift of that number: the eight hours from ``number`` × SHIFT_MS on (a window's: its start_ms // SHIFT_MS)."""
    start = number * SHIFT_MS
    at = dt.datetime.fromtimestamp(start / 1000, core.BEIJING)
    hour = weekend_hour(start)
    return Shift(start, at.date().isoformat(), at.strftime("%m-%d"), at.hour, hour is not None, weekend_of(start), -1 if hour is None else hour)


class LineSum(NamedTuple):
    """What the records of one line of a table add up to: review_summary's figures and ev_line's as plain sums over whole windows, so
    that the sums of two lots of windows add up to those of both together (folded)."""
    records: int = 0
    windows: int = 0
    resting: int = 0
    filled_windows: int = 0     # the records with a fill (review_summary says why the name)
    windows_filled: int = 0
    filled: float = 0.0
    volume: float = 0.0
    pending: int = 0
    settled: int = 0
    wins: int = 0
    losses: int = 0
    ties: int = 0
    pnl: float = 0.0
    rebate: float = 0.0
    pending_cost: float = 0.0
    withdrawn: int = 0
    settled_shares: float = 0.0  # ev_line's from here on
    ev: float = 0.0
    var: float = 0.0
    both: int = 0
    hedged: float = 0.0
    one: int = 0
    won: int = 0
    excess_pnl: float = 0.0
    windows_resting: int = 0     # 1.155.59: windows, not records (review_summary)
    windows_pending: int = 0
    windows_settled: int = 0
    windows_won: int = 0
    windows_lost: int = 0
    windows_tied: int = 0


class SideSum(NamedTuple):
    """review_side's figures as sums."""
    records: int = 0
    filled_windows: int = 0
    filled: float = 0.0
    volume: float = 0.0
    settled: int = 0
    wins: int = 0
    losses: int = 0
    ties: int = 0
    pnl: float = 0.0
    rebate: float = 0.0


class GroupSum(NamedTuple):
    """A line of card_diag's by-the-hour and by-the-lead tables: windows with a fill."""
    windows: int = 0
    settled: int = 0
    pnl: float = 0.0
    one: int = 0
    won: int = 0


class DiagSum(NamedTuple):
    """card_diag's windows as sums: every one with a fill; those one-sided or unequal (``one``: the excess); those hedged (``both``)."""
    windows: int = 0
    done: int = 0
    one: int = 0
    won: int = 0
    pnl: float = 0.0
    ev: float = 0.0
    var: float = 0.0
    shares: float = 0.0
    won_shares: float = 0.0
    cost: float = 0.0
    both: int = 0
    both_done: int = 0
    hedged: float = 0.0
    both_one: int = 0
    both_won: int = 0


class CancelSum(NamedTuple):
    """cancel_study's records as sums."""
    n: int = 0
    pnl: float = 0.0
    unknown: int = 0
    late_n: int = 0
    late_pnl: float = 0.0


class LeadSum(NamedTuple):
    """...those whose first fill was seen in one of its spans (CANCEL_LEADS)."""
    n: int = 0
    one: int = 0
    pnl: float = 0.0


class CutSum(NamedTuple):
    """...and what one of its cancel times (CANCEL_CUTS_S) would have kept and avoided of them; ``timeless``: the P&L among the kept of
    shares first seen after their record's own cancel."""
    n: int = 0
    pnl: float = 0.0
    avoided: float = 0.0
    late_n: int = 0
    late_pnl: float = 0.0
    timeless: float = 0.0


def folded(kind: Any, sums: list) -> Any:
    """Several sums of a ``kind`` as one; its nothing where there are none."""
    pause()  # (thousands of them a table: 26–39 ms in one stretch where measured, the whole list's)
    if len(sums) == 1:
        return sums[0]
    return kind._make(map(sum, zip(*sums))) if sums else kind()


def gathered(kind: Any, tables: Iterable[dict]) -> dict:
    """Several tables of sums (key -> a ``kind``) as one table."""
    by: dict[Any, list] = {}
    for table in tables:
        for key, value in table.items():
            by.setdefault(key, []).append(value)
    return {key: folded(kind, values) for key, values in by.items()}


class CardShift:
    """One card's records whose windows start in one shift — or any lot of records (of) — summed for every table of the review. Each kind
    of sum is made when it is first asked for, from the figures of the records with a fill (``quotes``); all of them at once, and those
    figures let go, where the sums are to be kept (whole).

    A record without a fill — nineteen of twenty of a day's, and nearly all of the shifts that still change — adds a record, its
    window, and whether it rests or was withdrawn: it is counted without its figures being made (count)."""
    MADE = ("total", "levels", "prices", "hours", "sides", "diag", "cancel", "bets", "waits", "filled")
    __slots__ = ("card", "key", "usd", "wins", "rest", "idle_levels", "idle_hours", "sent", "quotes", *MADE)

    def __init__(self, card: str = "", key: str = "") -> None:
        self.card, self.key = card, key     # the review's name of the card, and its key (level_card)
        self.usd = 0.0                      # what its resting orders bid
        self.wins: dict[str, tuple] = {}    # window -> (its Beijing hour, the levels of its records)
        self.rest: dict[str, dict] = {}     # ...of those with a record resting: window -> the levels of these (1.155.59)
        self.idle_levels: dict[tuple, list] = {}  # (price, shares) -> [records, resting, withdrawn] of the records without a fill
        self.idle_hours: dict[int, list] = {}     # ...and by the hour
        self.sent = [0, 0]                  # ...their orders sent, up and down
        self.quotes: list[tuple] = []       # (its place among the records, the record, its quote_made) of each record with a fill

    def __getattr__(self, name: str) -> Any:  # (one of the sums, not made yet)
        if name not in CardShift.MADE:
            raise AttributeError(name)
        value = getattr(self, "make_" + name)()
        setattr(self, name, value)
        return value

    def seen(self, window: str, hour: int, level: tuple, active: bool) -> None:
        """A record's window and level noted, and that it rests."""
        held = self.wins.get(window)
        if held is None:
            held = self.wins[window] = (hour, {})
        held[1][level] = None
        if active:
            self.rest.setdefault(window, {})[level] = None

    def count(self, hour: int, level: tuple, active: bool, accounted: bool, up: bool, down: bool) -> None:
        """A record without a fill."""
        for held, key in ((self.idle_levels, level), (self.idle_hours, hour)):
            c = held.get(key)
            if c is None:
                c = held[key] = [0, 0, 0]
            c[0] += 1
            c[1] += active
            c[2] += accounted
        self.sent[0] += up
        self.sent[1] += down
        if active:
            self.usd += level[0] * level[1] * (up + down)

    def take(self, at: int, pair: dict | None, q: dict) -> None:
        """A record with a fill."""
        self.quotes.append((at, pair, q))
        if q["active"]:
            self.usd += q["price"] * q["shares"] * sum(q["sent"].values())

    @classmethod
    def of(cls, qs: Iterable[dict]) -> CardShift:
        """Any quotes (quote_of), as one."""
        out = cls()
        for at, q in enumerate(paced(qs)):
            level = (q["price"], q["shares"])
            out.seen(q["window"], q["hour"], level, q["active"])
            if q["filled"] > 0:
                out.take(at, None, q)
            else:
                out.count(q["hour"], level, q["active"], q["accounted"], q["sent"]["up"], q["sent"]["down"])
        return out

    def whole(self) -> CardShift:
        """Every sum made, the figures they were made of let go."""
        for name in CardShift.MADE:
            getattr(self, name)
            pause()
        self.quotes, self.rest, self.idle_levels, self.idle_hours = [], {}, {}, {}
        self.wins = {window: (hour, tuple(levels)) for window, (hour, levels) in self.wins.items()}
        return self

    def line(self, qs: list[dict], idle: list | None, windows: int, rest: int) -> LineSum:
        """The sum of a group: its records with a fill (``qs``), those without one (``idle``), its windows, those with one resting (``rest``)."""
        got = line_terms(qs) if qs else LineSum()
        n, resting, withdrawn = idle or (0, 0, 0)
        return got._replace(records=got.records + n, windows=windows, resting=got.resting + resting, withdrawn=got.withdrawn + withdrawn, windows_resting=rest)

    def grouped(self, of: Any) -> dict:
        """The figures of the records with a fill, by ``of``."""
        by: dict[Any, list] = {}
        for _, _, q in self.quotes:
            by.setdefault(of(q), []).append(q)
        return by

    def make_total(self) -> LineSum:
        idle = [sum(c) for c in zip(*self.idle_hours.values())]
        return self.line([q for _, _, q in self.quotes], idle, len(self.wins), len(self.rest))

    def make_levels(self) -> dict[tuple, LineSum]:
        windows = collections.Counter(level for _, levels in self.wins.values() for level in levels)
        rest = collections.Counter(level for levels in self.rest.values() for level in levels)
        qs = self.grouped(lambda q: (q["price"], q["shares"]))
        return {level: self.line(qs.get(level, []), self.idle_levels.get(level), n, rest[level]) for level, n in windows.items()}

    def make_prices(self) -> dict[float, LineSum]:
        """...by the price alone: a level's own sum, but for a price quoted in more than one size, whose windows may hold both."""
        sizes: dict[float, list] = {}
        for level in self.levels:
            sizes.setdefault(level[0], []).append(level)
        out = {}
        for price, levels in sizes.items():
            if len(levels) == 1:
                out[price] = self.levels[levels[0]]
                continue
            idle = [sum(c) for c in zip(*(self.idle_levels[level] for level in levels if level in self.idle_levels))]
            out[price] = self.line([q for _, _, q in self.quotes if q["price"] == price], idle,
                                   sum(1 for _, held in self.wins.values() if any(level in held for level in levels)),
                                   sum(1 for held in self.rest.values() if any(level in held for level in levels)))
        return out

    def make_hours(self) -> dict[int, LineSum]:
        windows = collections.Counter(hour for hour, _ in self.wins.values())
        rest = collections.Counter(self.wins[window][0] for window in self.rest)
        qs = self.grouped(lambda q: q["hour"])
        return {hour: self.line(qs.get(hour, []), self.idle_hours.get(hour), n, rest[hour]) for hour, n in windows.items()}

    def make_sides(self) -> tuple[SideSum, SideSum]:
        qs = [q for _, _, q in self.quotes]
        up, down = side_terms("up", qs), side_terms("down", qs)
        return up._replace(records=up.records + self.sent[0]), down._replace(records=down.records + self.sent[1])

    def make_diag(self) -> tuple[DiagSum, dict, dict]:
        return diag_terms([q for _, _, q in self.quotes])

    def make_cancel(self) -> tuple[CancelSum, dict, tuple]:
        return cancel_terms([q for _, _, q in self.quotes])

    def make_bets(self) -> list[dict]:
        return bets_of((pair, q) for _, pair, q in self.quotes)

    def make_waits(self) -> list[dict]:
        return waits_of((pair, q) for _, pair, q in self.quotes)

    def make_filled(self) -> tuple:
        return tuple((at, pair) for at, pair, _ in self.quotes)


def card_shifts(rows: Iterable[dict]) -> dict[tuple[str, str], CardShift]:
    """The records ``rows`` — of one shift, in the ledger's order — by card: (the review's name of it, its key) -> CardShift. A record
    no order of which was ever placed is none (review)."""
    out: dict[tuple[str, str], CardShift] = {}
    whose: dict[tuple, CardShift] = {}  # (a record's name, its key: a window's records share them) -> its card's
    levels: dict[tuple, tuple] = {}     # (one object a level, not one a record)
    for at, pair in enumerate(paced(rows)):
        orders = pair.get("orders") or {}
        up, down = orders.get("up"), orders.get("down")
        sent_up = up is not None and up.get("state") not in NEVER_PLACED
        sent_down = down is not None and down.get("state") not in NEVER_PLACED
        if not (sent_up or sent_down) and not any(o.get("state") not in NEVER_PLACED for o in orders.values()):
            continue
        name = (pair.get("name"), pair.get("key"))
        held = whose.get(name)
        if held is None:
            card = str(name[0] or name[1] or "").rsplit(" ", 1)[0]  # (quote_made's)
            key = level_card({"key": str(name[1] or ""), "card": card})
            held = whose[name] = out.setdefault((card, key), CardShift(card, key))
        start = int(pair.get("start_ms") or 0)
        hour = (start // 3_600_000 + 8) % 24  # (Beijing's; no summer time there)
        price, shares = pair.get("price"), pair.get("shares")
        level = (float(price), float(shares)) if price and shares else pair_quote(pair)
        level = levels.setdefault(level, level)
        active = pair.get("phase") == "active"
        held.seen(window_of(pair), hour, level, active)
        if has_fill(pair):
            held.take(at, pair, quote_made(pair))
            pause()
        else:
            held.count(hour, level, active, bool(pair.get("accounted")), sent_up, sent_down)
    return out


class Sheet:
    """The mode's records for one build of the review's data, summed by shift and card: what the tables are added up from. A
    controller's ledger gives its own (Ledger.sheet: the sums of the shifts nothing changed in since are the ones it keeps); any other
    records are summed for the call (sheet_of) — each shift when a table first asks for it.

    It stands for the records as they were listed: a build that is made in slices (live.ReviewWarm) adds up one sheet, whatever moves
    under it. It is walked like the list of records it was made of."""
    def __init__(self, rows: Iterable[dict], ledger: Ledger | None = None) -> None:
        self.rows = rows if isinstance(rows, list) else list(rows)
        self.ledger = ledger
        self.marks = dict(ledger.touched) if ledger is not None else None  # shift -> how often a record of it had changed as they were listed
        self.made: dict[int, dict] = {}         # shift -> its cards, as this sheet has them
        self.lots: dict[int, list] | None = None  # shift -> its records, of the shifts to be summed anew
        self.cuts: dict[tuple, dict] = {}       # (shift, from when) -> its cards over the windows from then on (span)
        self.twins: dict[tuple, tuple] = {}     # (a CardShift, the archive's counts: their ids) -> the two, its windows that have archived records too (both)

    def __iter__(self) -> Any:
        return iter(self.rows)

    def __len__(self) -> int:
        return len(self.rows)

    def stale(self, number: int) -> bool:
        kept = self.ledger.shifts.get(number) if self.ledger is not None else None
        return kept is None or kept[0] != self.marks[number]

    def lot(self, number: int) -> list[dict]:
        """A shift's records — of the shifts whose sums do not stand: one walk of every record for all of them."""
        if self.lots is None:
            lots: dict[int, list] = {} if self.marks is None else {n: [] for n in self.marks if self.stale(n)}
            for pair in paced(self.rows):
                n = int(pair.get("start_ms") or 0) // SHIFT_MS
                if self.marks is None:
                    lots.setdefault(n, []).append(pair)
                elif (held := lots.get(n)) is not None:
                    held.append(pair)
            self.lots = lots
        if number not in self.lots:  # (its sums stood as the others were gathered)
            self.lots[number] = [p for p in paced(self.rows) if int(p.get("start_ms") or 0) // SHIFT_MS == number]
        return self.lots[number]

    def shifts(self) -> list[int]:
        """The shifts there are records of, the earliest first."""
        if self.marks is not None:
            return sorted(self.marks)
        self.lot(0)  # (every record by its shift; the first one's own list, empty, is no shift)
        return sorted(number for number, lot in (self.lots or {}).items() if lot)

    def cards(self, number: int) -> dict[tuple[str, str], CardShift]:
        """A shift's records by card."""
        held = self.made.get(number)
        if held is None:
            if self.marks is None:
                held = card_shifts(self.lot(number))
            elif self.stale(number):
                held = {name: card.whole() for name, card in card_shifts(self.lot(number)).items()}
                self.lots[number] = []  # (summed: the records are let go)
                kept = self.ledger.shifts.get(number)
                if kept is None or kept[0] < self.marks[number]:  # (not over a later build's, made while this one was made in slices)
                    self.ledger.shifts[number] = (self.marks[number], held)
            else:
                held = self.ledger.shifts[number][1]
            self.made[number] = held
        return held

    def since(self, number: int, since_ms: int) -> dict[tuple[str, str], CardShift]:
        """...of those of its windows alone that start from ``since_ms`` on."""
        held = self.cuts.get((number, since_ms))
        if held is None:
            lot = [p for p in paced(self.rows) if since_ms <= (start := int(p.get("start_ms") or 0)) and start // SHIFT_MS == number]
            held = self.cuts[(number, since_ms)] = card_shifts(lot)
        return held

    def span(self, first: str = "", last: str = "9999-12-31", since_ms: int = 0, week: str | None = "", keep: Any = None) -> list[tuple[Shift, CardShift]]:
        """(a shift, one card's records in it) of the Beijing dates ``first``..``last``, the earliest first: the windows from ``since_ms`` on,
        of ``week`` (in_span; None: a weekend's and a weekday's windows each by their own week), of the cards ``keep`` says."""
        out = []
        for number in self.shifts():
            shift = shift_of(number)
            if shift.start_ms + SHIFT_MS <= since_ms:
                continue
            if not in_span(shift.start_ms, shift.date, first, last, week if week is not None else "weekend" if shift.weekend else "weekday"):
                continue
            cards = self.cards(number) if shift.start_ms >= since_ms else self.since(number, since_ms)
            out += [(shift, card) for card in cards.values() if keep is None or keep(card.card)]
        return out

    def both(self, spanned: list[tuple[Shift, CardShift]], old: ArchiveShare | None, kinds: Iterable[str]) -> dict[tuple[str, Any], int]:
        """(kind, key) -> how many windows of the records ``spanned`` the archive's counts have on that line of the review's tables too
        (review_lines; ArchiveShare.known): one window each, not two."""
        out: dict[tuple[str, Any], int] = {}
        if old is None:
            return out
        kinds = frozenset(kinds)
        for shift, card in spanned:
            pause()
            held = self.twins.get((id(card), id(old)))
            if held is None:  # (the two kept with it: another object may get the number of one let go)
                held = self.twins[(id(card), id(old))] = (card, old, [(hour, levels, lines) for window, (hour, levels) in card.wins.items() if (lines := old.known.get(window))])
            twins = held[2]
            if not twins:
                continue
            whole = [(kind, key) for kind, key in (("all", ""), ("date", shift.date), ("day", shift.day), ("card", card.card), ("week", shift.weekend),
                                                   ("cdate", (card.card, shift.date))) if kind in kinds]
            for hour, levels, lines in twins:
                keys = [*whole, *([("hour", (card.card, hour))] if "hour" in kinds else ()), *((("level", k) for k in levels) if "level" in kinds else ()),
                        *((("ldate", (k, shift.date)) for k in levels) if "ldate" in kinds else ())]
                for kind, key in keys:
                    line = old.lines[kind].get(key)
                    if line is not None and line in lines:
                        out[(kind, key)] = out.get((kind, key), 0) + 1
        return out

    def recent(self, spanned: list[tuple[Shift, CardShift]], n: int) -> list[dict]:
        """The last ``n`` records with a fill of those ``spanned``, the newest window first (RECENT_SHOWN of each)."""
        pause()
        lots: dict[int, list] = {}
        for shift, card in spanned:
            if card.filled:
                lots.setdefault(shift.start_ms, []).extend(card.filled)
        out: list[dict] = []
        for start in sorted(lots, reverse=True):
            out += [pair for _, pair in sorted(lots[start], key=lambda x: (-int(x[1].get("start_ms") or 0), x[0]))]
            if len(out) >= n:
                break
        return [{k: q[k] for k in RECENT_SHOWN} for q in map(quote_made, out[:n])]


RECENT_SHOWN = ("start_ms", "name", "key", "filled_up", "filled_down", "price", "volume", "result", "pnl", "status", "lead_min", "cancel_s", "attempt", "fill_lead_min")


def sheet_of(rows: Any) -> Sheet:
    """Records as the review's tables are added up from them: a sheet as it is, any others summed for this call."""
    return rows if isinstance(rows, Sheet) else Sheet(rows)


class ArchiveLine:
    """What the archive adds to one line of a review table: so many records, of so many windows, the latest starting then."""
    __slots__ = ("records", "windows", "latest")

    def __init__(self) -> None:
        self.records = self.windows = 0
        self.latest: float = -math.inf


class ArchiveShare:
    """The archive's share of the review's figures (review's ``old``), kept from one call to the next by
    LiveBot.preopen_review. Audit PRE-LEDGER-GROWTH, the follow-up: the page counts the archived records as it always
    did, and for that every call read the whole archive off the file and parsed it, record by record, on the bot's one
    event loop — twice a build of journal.json, a build a minute while the page is open: at 42,000 archived two seconds a
    call where the same history, all in memory, had taken one, and the one cost left that grew with the history.

    An archived record is a finished quote that filled nothing (archivable). All it adds to any table is a record, a
    withdrawn one, its window, and an order sent on a side — so the archive is read once, those counts are kept by table
    and line (``lines``, ``sent``), and from then on only the rows moved in since are read (``top``: a pass appends, the
    rowids grow). Windows are the one thing counts do not add up: a window with an archived record and a working one
    (its other level filled) is one window. ``known`` says, for the windows of the working records alone, on which lines
    their archived records are counted; a window it does not hold is looked up in the archive by its keys (learn). So
    what is kept grows with the working records and the days of history, not with the archive.

    The archive is read whole again (read) when its rows did not only grow: a record of it replaced in place by a pass
    (Ledger.rewrites); rows gone or put in by another hand (the last row counted is no longer where it was, or the rows
    do not add up to the count); or other records than before in both tables — those are counted as the working records
    they are and passed by here (``skip``). What another hand changes leaving every key where it was — a body rewritten
    in place — is not seen before the next start. And the counts are not used at all (fits) when the archive holds a
    record that is no plain withdrawn quote, or one of a window after today's: the page reads the archive record by
    record then, as it did — a small one; a large one is left out and said (LiveBot.preopen_review_build).

    1.154.53: after a start the first call read the archive whole, once — on the bot's one event loop: 187,104 records
    and 20.8 s on 11-26. The read is cut into steps (ShareWork) that a background task takes one at a time
    (LiveBot.preopen_share_keeper); a caller on the loop reads only what is little (read, whole=False). And the counts
    are kept in the ledger's file (state / restored, share_save / share_load), so a start reads only the rows archived
    since — while the archive's generation in that file (share_gen) is the one they were counted under: a pass that
    replaces a row of the archive in place moves it on in the same transaction (Ledger.archive_old). A version before
    this one run on the file in between does not: what it replaced in place then is not seen (a count or two of
    withdrawn quotes off, never a fill or a P&L) until the archive is next read whole."""
    def __init__(self, path: str = "") -> None:
        self.path = path
        self.top = self.count = 0  # the archive's rows counted here: those up to this rowid, this many
        self.last: tuple | None = None  # ...the last of them, as (its key,)
        self.skip: frozenset[str] = frozenset()  # the keys that were working records' too when it was read: counted there, not here
        self.rewrites = Ledger.rewrites
        self.plain = True  # every record counted is a plain withdrawn quote (quote)
        self.lines: dict[str, dict[Any, ArchiveLine]] = {kind: {} for kind in REVIEW_KINDS}
        self.sent = {"up": 0, "down": 0}  # the records counted with an order sent on the side
        self.known: dict[str, tuple] = {}  # window -> the lines its archived records are counted on: the working records' windows (every window of the archive while it is read whole)

    def twin(self) -> ArchiveShare:
        """These counts once more, to be brought up to date in another thread while these stay in use (1.155.49: LiveBot.preopen_share_round)."""
        out = ArchiveShare(self.path)
        out.top, out.count, out.last, out.skip, out.rewrites, out.plain, out.sent = self.top, self.count, self.last, self.skip, self.rewrites, self.plain, dict(self.sent)
        same: dict[int, ArchiveLine] = {}
        for kind, lines in self.lines.items():
            for key, line in lines.items():
                same[id(line)] = copied = out.lines[kind][key] = ArchiveLine()
                copied.records, copied.windows, copied.latest = line.records, line.windows, line.latest
        out.known = {window: tuple(same[id(line)] for line in lines) for window, lines in self.known.items()}
        return out

    def quote(self, slug: str, pair: dict) -> dict | None:
        """An archived record as the review counts it (quote_of); None for one not counted here: no order of it ever placed
        (review passes those by), a working record too (``skip``), or no plain withdrawn quote under its own key — which
        leaves these counts no use (``plain``)."""
        if not any(o.get("state") not in NEVER_PLACED for o in (pair.get("orders") or {}).values()):
            return None
        if pair.get("slug") != slug:  # (the working records are told from the archived ones by their keys)
            self.plain = False
            return None
        if slug in self.skip:
            return None
        q = quote_of(pair)
        if (q["active"] or not q["accounted"] or q["filled_up"] != 0 or q["filled_down"] != 0
                or not (0 <= q["price"] < math.inf and math.isfinite(q["shares"]))):  # (a price that is a number: nothing filled at it is no volume)
            self.plain = False
            return None
        return q

    def add(self, slug: str, pair: dict) -> None:
        """One more archived record counted: a record on each of its lines, and a window on those where no archived record of
        its window was counted before (``known`` holds the window, or the archive has no earlier record of it)."""
        q = self.quote(slug, pair)
        if q is None:
            return
        seen = self.known.get(q["window"], ())
        for kind, key in review_lines(q):
            line = self.lines[kind].get(key)
            if line is None:
                line = self.lines[kind][key] = ArchiveLine()
            line.records += 1
            line.latest = max(line.latest, q["start_ms"])
            if line not in seen:
                line.windows += 1
                seen += (line,)
        self.known[q["window"]] = seen
        for side in ("up", "down"):
            self.sent[side] += q["sent"][side]

    def learn(self, conn: sqlite3.Connection, window: str) -> None:
        """``known`` for a window it does not hold: the lines the archive's records of that window are counted on, read off
        the archive by the keys a window's records have — <window>, <window>#<level>, either with @<attempt>
        (record_key, window_of) — among the rows counted (those up to ``top``: none of an archive nothing was moved into yet)."""
        seen: tuple = ()
        if not self.top:
            self.known[window] = seen
            return
        for slug, body in conn.execute("SELECT slug, body FROM archive WHERE rowid <= ? AND (slug = ? OR (slug >= ? AND slug < ?) OR (slug >= ? AND slug < ?))",
                                       (self.top, window, window + "#", window + "$", window + "@", window + "A")):
            q = self.quote(slug, json.loads(body))
            if q is not None and q["window"] == window:
                seen += tuple(line for kind, key in review_lines(q) if (line := self.lines[kind][key]) not in seen)
        self.known[window] = seen

    @classmethod
    def read(cls, conn: sqlite3.Connection, path: str, rows: list[dict], kept: ArchiveShare | None = None, whole: bool = True) -> ArchiveShare:
        """The archive's share as the archive is now, for the working records ``rows``: ``kept`` — the last call's — with the
        rows moved in since counted in (none read when there are none), or the archive read whole (the first call, a
        ledger in memory, another file, and whenever its rows did not only grow: the class's own words). ``known`` then
        holds the windows of ``rows`` and no other. ``kept`` is changed in place: after an error it is no use.
        1.154.53: the work itself is ShareWork's, a step at a time — here to its end. ``whole`` false: only while that is
        little (SHARE_LOOP_ROWS rows to read, SHARE_LOOP_WINDOWS windows to look up) — else ShareBehind, nothing read and
        ``kept`` as it was: the caller is on the event loop, and the rest is a background task's (LiveBot.preopen_share_round)."""
        work = ShareWork(conn, path, rows, kept)
        if not whole and path != ":memory:" and work.heavy():  # (a ledger in memory is read whole at every call, as it always was: no counts of it are kept)
            raise ShareBehind(f"归档 {work.total} 条里还有 {work.rows_left} 条没计数、{work.windows_left} 个场次没查", work.total)
        while work.step(SHARE_READ_STEP):
            pass
        return work.share

    def state(self, gen: int) -> dict:
        """These counts as they are kept in the ledger's file (share_save): everything but ``known``, which is the working
        records' and looked up again (learn). ``gen``: the archive's generation they were counted under (share_gen)."""
        return {"v": SHARE_VERSION, "kinds": list(REVIEW_KINDS), "gen": int(gen), "top": self.top, "count": self.count, "last": list(self.last) if self.last else None,
                "skip": sorted(self.skip), "plain": self.plain, "sent": dict(self.sent),
                "lines": {kind: [[key, line.records, line.windows, None if line.latest == -math.inf else line.latest] for key, line in lines.items()]
                          for kind, lines in self.lines.items()}}

    @classmethod
    def restored(cls, path: str, state: Any, gen: int) -> ArchiveShare | None:
        """The counts kept in the file as a share again — None when they are not this code's (SHARE_VERSION, the tables' kinds),
        not of this generation of the archive, or not what state() writes. Whether the archive is still the rows they were
        counted from is read's own check, as for a share kept in memory (the last row where it was, the rows adding up)."""
        thaw = lambda k: tuple(thaw(x) for x in k) if isinstance(k, list) else k
        try:
            if state["v"] != SHARE_VERSION or state["kinds"] != list(REVIEW_KINDS) or int(state["gen"]) != int(gen):
                return None
            share = cls(path)
            share.top, share.count = int(state["top"]), int(state["count"])
            share.last = tuple(state["last"]) if state["last"] else None
            share.skip, share.plain = frozenset(state["skip"]), bool(state["plain"])
            share.sent = {"up": int(state["sent"]["up"]), "down": int(state["sent"]["down"])}
            for kind in REVIEW_KINDS:
                for key, records, windows, latest in state["lines"][kind]:
                    line = share.lines[kind][thaw(key)] = ArchiveLine()
                    line.records, line.windows, line.latest = int(records), int(windows), -math.inf if latest is None else latest
            return share
        except (KeyError, TypeError, ValueError):
            return None

    def fits(self, now_ms: int) -> bool:
        """Whether these counts can stand for the archive's records in review(…, now_ms): each a plain withdrawn quote
        (``plain``), none of a window after today's — the daily summary's total takes today's and earlier (a clock set
        back)."""
        today = dt.datetime.fromtimestamp(now_ms / 1000, core.BEIJING).date().isoformat()
        return self.plain and all(date <= today for date in self.lines["date"])

    def counted(self, r: dict, kind: str, key: Any, both: Mapping[tuple[str, Any], int]) -> dict:
        """A review_summary line with the archive's records of the same line counted in: that many more records, withdrawn every one, and
        their windows but those the line has a record of already (``both``: Sheet.both)."""
        line = self.lines[kind].get(key)
        if line is not None:
            r["records"] += line.records
            r["withdrawn"] += line.records
            r["windows"] += line.windows - both.get((kind, key), 0)
        return r

    def sided(self, r: dict, side: str) -> dict:
        """A review_side line with the archive's orders sent on that side counted in (none of them filled)."""
        r["records"] += self.sent[side]
        return r


MOVED_WORD = "开盘前预挂：%d 条早已结束、已撤且没成交的记录移入归档（复盘页照常统计），工作记录 %d 条"


def opened_ledger(path: str, now_ms: int) -> Ledger:
    """A start's ledger, opened and read in a thread (LiveBot.preopen_open, 1.155.49), its old finished quotes moved to the archive on the way
    (Controller.archive). A move that fails is that controller's to make again, and to say."""
    ledger = Ledger(path, True)
    try:
        if moved := ledger.archive_old(now_ms):
            LOG.info(MOVED_WORD, moved, len(ledger.rows))
    except Exception as error:
        LOG.warning("开盘前预挂旧记录归档没做成，启动预挂时再做：%s", core.clean_error(error) or type(error).__name__)
    return ledger


class ShareBehind(Exception):
    """ArchiveShare.read(whole=False): bringing the share up to date is more than a call on the event loop may do. ``total``:
    the archive's records."""
    def __init__(self, text: str, total: int = 0) -> None:
        super().__init__(text)
        self.total = int(total)


SHARE_VERSION = 1           # of the counts kept in the file (ArchiveShare.state): another number when what an archived record adds to a table changes
SHARE_KEY, SHARE_GEN_KEY = "archive_share", "archive_gen"  # the ledger's settings they are kept under, and the archive's generation (share_gen)
SHARE_READ_STEP = 1_000     # ArchiveShare.read: the archive's rows a query (never the whole of it in memory)
SHARE_STEP = 100            # the background preparation: rows read / windows looked up before the event loop has its turn (a hundredth of a second each)
SHARE_STEP_S = 0.02         # 1.154.66: ...or this long, whichever comes first — 11-26 19:07, after a start: a step of a hundred windows' look-ups held the
#                             event loop 1,031 ms (the archive's pages not in the disk's cache yet: each look-up a read of the disk, on the loop)
SHARE_LOOP_ROWS = 2_000     # a call on the event loop reads no more rows of the archive than this (an hour's pass moves a few hundred in)...
SHARE_LOOP_WINDOWS = 1_500  # ...and looks up no more windows it does not hold


class ShareWork:
    """ArchiveShare.read a step at a time (1.154.53). 11-26: the first call after a start read the archive whole on the
    bot's one event loop — 187,104 records, 20.8 s in which no book was read, no order sent or withdrawn (/diag: 主循环最长
    20783 ms，卡在 preopen.read) — whatever asked for the review first: the page, /journal, /summary, /export. And the
    archive grows by some 14,000 records a day. The same work, in the same order, cut into steps: read() runs them to the
    end where that is little; a background task (LiveBot.preopen_share_round) takes a step, lets the loop have its
    turn, and takes the next. ``kept`` is changed in place as the steps go: nobody else may use it meanwhile.

    The rows are read a page at a time by their rowid (no statement stays open between two steps). Rows a pass appends
    while the steps go are read at the end like any others; a row replaced in place meanwhile is Ledger.rewrites' to say
    (``stale``: the work is begun again)."""
    def __init__(self, conn: sqlite3.Connection, path: str, rows: list[dict], kept: ArchiveShare | None = None) -> None:
        self.conn, self.path = conn, path
        self.windows = {window_of(p) for p in rows}
        self.todo: list[str] = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive'").fetchone() is None:
            self.share, self.fresh, self.stage, self.rows_left, self.windows_left, self.total = ArchiveShare(path), True, "done", 0, 0, 0  # (a file nothing was moved in yet)
            return
        count = self.total = conn.execute("SELECT COUNT(*) FROM archive").fetchone()[0]
        removed = purged_rows(conn)  # 1.155.10: the archived records deleted, their counts kept (Ledger.purge_archive)
        mine = [slug for slug in {p.get("slug") for p in rows} if isinstance(slug, str)]
        skip = frozenset(slug for at in range(0, len(mine), 500) for (slug,) in conn.execute(
            f"SELECT slug FROM archive WHERE slug IN ({','.join('?' * len(mine[at:at + 500]))})", mine[at:at + 500]))
        share = kept
        # still the rows it counted, and nothing but rows after them: the last of them is where it was, and they and the later ones are all there is
        # (1.155.10: with those deleted since counted — kept counts are the records deleted then and the rows read)
        fresh = (share is None or not share.count or path == ":memory:" or share.path != path or share.rewrites != Ledger.rewrites or share.skip != skip
                 or conn.execute("SELECT slug FROM archive WHERE rowid = ?", (share.top,)).fetchone() != share.last
                 or share.count + conn.execute("SELECT COUNT(*) FROM archive WHERE rowid > ?", (share.top,)).fetchone()[0] != count + removed)
        if fresh:
            # 1.155.10: counted from the start — the records deleted from the archive first, by their counts kept (none: an empty share;
            # kept but unreadable: their number alone, and counts that cannot stand for the archive — fits — rather than short ones)
            share = (purged_share(conn, path) if removed else None) or ArchiveShare(path)
            if removed and share.count != removed:
                share = ArchiveShare(path)
                share.count, share.plain = removed, False
            share.skip = skip
        self.share, self.fresh, self.stage = share, fresh, "rows"
        self.reached, self.added = share.top, 0
        self.rows_left = count + removed - share.count  # (a fresh one's count is what was deleted: every row)
        self.windows_left = 0 if fresh else len(self.windows - share.known.keys())  # (read whole, every window of the archive is held: none to look up)

    @property
    def done(self) -> bool:
        return self.stage == "done"

    @property
    def stale(self) -> bool:
        """A row of the archive was replaced in place since this work began: what was counted of it may not be it any more."""
        return self.share.rewrites != Ledger.rewrites

    def heavy(self) -> bool:
        """More than a call on the event loop may do (ArchiveShare.read, whole=False)."""
        return self.rows_left > SHARE_LOOP_ROWS or self.windows_left > SHARE_LOOP_WINDOWS

    def step(self, n: int = SHARE_STEP, budget_s: float | None = None) -> bool:
        """The next ``n`` rows read and counted — then, the rows done, the next ``n`` windows looked up; whether more is left.
        ``budget_s`` (1.154.66): no longer than that either — what is left the next step's (a page cut short is read on from
        the row it reached)."""
        share = self.share
        began = time.perf_counter()
        over = lambda: budget_s is not None and time.perf_counter() - began >= budget_s
        if self.stage == "rows":
            page = self.conn.execute("SELECT rowid, slug, body FROM archive WHERE rowid > ? ORDER BY rowid LIMIT ?", (self.reached, n)).fetchall()
            done = 0
            for rowid, slug, body in page:
                pair = json.loads(body)
                if not self.fresh and window_of(pair) not in share.known:  # (a window quoted and archived since the last call: an earlier record of it would be among the rows counted)
                    share.learn(self.conn, window_of(pair))
                share.add(slug, pair)
                self.reached, self.added, share.last = rowid, self.added + 1, (slug,)
                done += 1
                if done < len(page) and over():
                    self.rows_left = max(0, self.rows_left - done)
                    return True  # (the page's rest from the row reached, next step)
            self.rows_left = max(0, self.rows_left - len(page))
            if len(page) < n:
                share.top, share.count = self.reached, share.count + self.added
                self.todo = sorted(self.windows - share.known.keys())
                self.stage, self.rows_left = "windows", 0
            return True
        if self.stage == "windows":
            part, self.todo = self.todo[:n], self.todo[n:]
            for at, window in enumerate(part):
                if self.fresh:
                    share.known[window] = ()  # (every window of the archive is held just now: this one has no record there)
                else:
                    share.learn(self.conn, window)
                    if at + 1 < len(part) and over():
                        self.todo = part[at + 1:] + self.todo  # (the rest of this part, next step)
                        break
            self.windows_left = 0 if self.fresh else len(self.todo)
            if not self.todo:
                share.known = {window: share.known[window] for window in self.windows}
                self.stage = "done"
        return not self.done


class ShareReader:
    """ShareWork beside the event loop (1.155.49): its look-ups are reads of the archive all over the disk, waited for one by one — 49.8 s of the
    event loop's first ten minutes after the start of 12-24 (/diag), a step up to 2.1 s. On a connection of its own, in the threads
    begin and step are called in, one at a time.

    Made on the event loop, beside the records the counts are to go with (``rows``; None: the file's own, the mode off): the archive is
    looked over as it is at that moment (a read begun here), so no pass falls between the two. The rows it reads after that are
    those of the moment they are read, as ShareWork's steps always were."""
    def __init__(self, path: str, rows: list[dict] | None, kept: ArchiveShare | None) -> None:
        self.path, self.rows, self.kept, self.rewrites = path, rows, kept, Ledger.rewrites
        self.lock, self.over = threading.Lock(), False
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.execute("BEGIN")
        self.conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()

    def turn(self, what: Any) -> Any:
        """``what``, in the calling thread, the connection its alone; let go here when the reader was closed meanwhile."""
        try:
            with self.lock:
                return what()
        finally:
            if self.over:
                self.close()

    def begin(self) -> ShareWork:
        return self.turn(self.first)

    def first(self) -> ShareWork:
        try:
            rows = self.rows if self.rows is not None else read_rows(self.path)
            self.work = ShareWork(self.conn, self.path, rows, self.kept if self.kept is not None else share_load(self.conn, self.path))
            if self.rewrites != Ledger.rewrites:
                self.work.share.rewrites = self.rewrites  # (a record of it replaced, or saved again, since this was made: not what is looked at here — begun again: stale)
        finally:
            self.conn.execute("COMMIT")
        self.rows = None
        return self.work

    def step(self) -> bool:
        return self.turn(lambda: self.work.step(budget_s=SHARE_STEP_S))

    def rest(self) -> None:
        """All that is left, where that is little (ShareWork.heavy)."""
        def all_of_it() -> None:
            while self.work.step(SHARE_READ_STEP):
                pass
        self.turn(all_of_it)

    def close(self) -> None:
        """Never under a statement another thread is in the middle of (a round cut short): that thread closes it then."""
        self.over = True
        if self.lock.acquire(blocking=False):
            try:
                self.conn.close()
            finally:
                self.lock.release()


def share_gen(conn: sqlite3.Connection) -> int:
    """The archive's generation as the file says it: one more each time a pass replaced a row of it in place (share_gen_bump);
    0 in a file that says none (nothing replaced since this was first kept, or no settings table)."""
    try:
        row = conn.execute("SELECT body FROM settings WHERE key = ?", (SHARE_GEN_KEY,)).fetchone()
        return int(row[0]) if row else 0  # (a bare number: no record is parsed for it)
    except (sqlite3.Error, TypeError, ValueError):
        return 0


def share_gen_bump(conn: sqlite3.Connection) -> None:
    """One more generation — inside the caller's transaction (Ledger.archive_old: with the rows that replaced one)."""
    conn.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body", (SHARE_GEN_KEY, str(share_gen(conn) + 1)))


def share_load(conn: sqlite3.Connection, path: str) -> ArchiveShare | None:
    """The archive's counts kept in the ledger's file (share_save) as a share to bring up to date — None when there are none,
    they cannot be read, or they are no use (ArchiveShare.restored). 1.154.53: after a start only the rows archived since
    are read; until then every start read the archive whole."""
    try:
        row = conn.execute("SELECT body FROM settings WHERE key = ?", (SHARE_KEY,)).fetchone()
        return ArchiveShare.restored(path, json.loads(row[0]), share_gen(conn)) if row else None
    except (sqlite3.Error, TypeError, ValueError):
        return None


def purged_rows(conn: sqlite3.Connection) -> int:
    """How many archived records were deleted with their counts kept (Ledger.purge_archive, 1.155.10): a bare number in the
    ledger's settings, written with them; 0 for none."""
    try:
        row = conn.execute("SELECT body FROM settings WHERE key = ?", (PURGED_N_KEY,)).fetchone()
        return int(row[0]) if row else 0
    except (sqlite3.Error, TypeError, ValueError):
        return 0


def purged_share(conn: sqlite3.Connection, path: str) -> ArchiveShare | None:
    """The counts of the archived records deleted so far (Ledger.purge_archive, 1.155.10) as a share the archive's rows are
    counted on top of (ShareWork, read from the start) — what review's tables counted of those records: records, windows,
    withdrawn, orders sent, by every line. None when none were deleted or the counts cannot be read. Kept under SHARE_VERSION
    and REVIEW_KINDS (ArchiveShare.restored): a change of what an archived record adds to a table carries these over too."""
    try:
        row = conn.execute("SELECT body FROM settings WHERE key = ?", (PURGED_KEY,)).fetchone()
        return ArchiveShare.restored(path, json.loads(row[0]), 0) if row else None
    except (sqlite3.Error, TypeError, ValueError):
        return None


def share_save(conn: sqlite3.Connection, share: ArchiveShare) -> bool:
    """These counts into the ledger's file, for the next start (one small row of its settings); False when they could not be
    written (a file without the table, a full disk: the next start reads the archive whole, as before — in the background)."""
    try:
        with conn:
            conn.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body",
                         (SHARE_KEY, json.dumps(share.state(share_gen(conn)), ensure_ascii=False)))
        return True
    except (sqlite3.Error, TypeError, ValueError):
        return False


def archive_share(source: Ledger | str, rows: list[dict], kept: ArchiveShare | None = None, whole: bool = True) -> ArchiveShare:
    """ArchiveShare.read on a ledger — a controller's, or while the mode is off the file's path (none there: an empty
    share) — whose working records are ``rows``; ``kept`` is what the last call returned (LiveBot.preopen_review).
    ``whole`` false: ShareBehind where that would be more than a call on the event loop may do (ArchiveShare.read)."""
    if not isinstance(source, str):
        return ArchiveShare.read(source.conn, source.path, rows, kept, whole)
    if source == ":memory:" or not Path(source).exists():
        return ArchiveShare(source)
    conn = sqlite3.connect(source)
    try:
        return ArchiveShare.read(conn, source, rows, kept, whole)
    finally:
        conn.close()


LISTING_CYCLE_MS = 15 * 60_000  # Predict lists one more window of a card every quarter hour (a day ahead): the next listing is expected a cycle after the last seen


def cycle_ms(key: str) -> int:
    """How often Predict lists one more window of a card: its window length (a 5-minute card's every five minutes, 1.137.0)."""
    card = next((r for r in core.preopen_cards() if r.key == key), None)
    return int(card.cycle_ms) if card is not None else LISTING_CYCLE_MS
LISTING_EARLY_MS, LISTING_LATE_MS = 30_000, 120_000  # ...and the discovery polls fast from this long before that moment until this long after it (or the listing)
SPRINT_EARLY_MS = 15_000        # 1.154.0: a window that entered the range is probed fast from this long before the soonest delay its
#                                 listing has come with lately (LISTING_LAGS of them, MIN_LAGS at least) — not from the entry: Predict lists
#                                 about 85 s on (11-06), and the minute of probes every 0.5 s before it was a quarter of the key's requests
LISTING_LAGS, MIN_LAGS = 40, 5
FAST_POLL_S = 0.5               # the fast poll's cadence (the queue position: the bid goes in within a second of the listing; 1.133.0: was 1 s)
LISTING_PROBE_S = 2.0           # ...and each card's next listing is probed this often the rest of the time (was the poll setting, 5 s); the older windows keep the poll's pace
PLACE_WORKERS = 4               # pairs placed side by side (three cards list at once, four levels each: twelve pairs — two workers took seconds)
PLACE_WORKERS_MORE = 2          # 1.154.59: ...and this many more for each further key of the mode's (PREOPEN_API_KEYS): four pairs at a time are
PLACE_WORKERS_MAX = 12          #   some 27 orders a second at a third of a second each, one key's eight tokens and 3.7 a second — up to this many
MORE_OFF_S = 600.0              # 1.154.59: a further key that refused a request outright (a 401 / 403) is left alone this long, then tried again
LANE_WAIT_MIN_S, LANE_WAIT_MAX_S = 0.005, 0.25  # ...and a request no key has a token for looks at the keys again no sooner and no later than this (lane_wait)
# 1.154.60 — the mode at Predict's real limits (PREOPEN_APP_TRADING_PER_MIN / PREOPEN_APP_GENERAL_PER_MIN: core.preopen_paces). 11-26 the user sent
# the Rate limits page of Predict's developer console: the limits are an app's, thousands of requests a minute, orders and cancels
# (Trading) counted apart from everything else (General) — where the bot paced each key to 220 a minute of both. With the pace
# out of the way the mode's own structure bounds it (a simulation of the deployed code, the key at 5,000 a minute or at 1,000
# alike: a full re-quote went at 19 windows a minute, a fresh account's first fill at 70): two withdrawn pairs verified at a
# time, each order read after the other and saved four times; four pairs placed at a time; five requests in flight a client,
# three of them reads; eight known windows re-read a pass, one after the other. These follow the paces now:
FAST_WORKERS_PER = 200          # a pair placed side by side for every this many orders a minute (20 at 3,880) ...
FAST_WORKERS_MAX = 32           #   ...at the most
FAST_READS_PER = 130            # a read in flight on the mode's low client, and on the fresh listings', for every this many reads a minute (28 at 3,560)
FAST_READS_MAX = 48
FAST_VERIFY_PER = 240           # a withdrawn pair verified side by side (its orders read together) for every this many reads a minute (15 at 3,560)
FAST_VERIFY_MAX = 32
FAST_REREAD_SHARE = 0.25        # the known windows re-read in a pass: this share of what the reads' pace gives in a poll's time (74 at 3,560, the poll five seconds)
FAST_REREAD_SIDE = 16           #   ...this many asked at a time
FAST_QUEUE_PER_WORKER = 40      # ...and they are re-read while fewer levels than this a worker wait in the queue (REREAD_QUEUE_MAX at the least)
PAGES_NEAR = 0.8                # 1.155.50: the owner is told once the open orders fill this share of the pages one read takes (safe_api's ORDERS_PAGES_MAX)
FAST_PAGE_S = 0.3               # the account snapshot's pace a page, at the least (ACCOUNT_PAGE_S × 220 / the reads' pace: 242 pages in 73 s, not six minutes)
NOTICE_FIGURES = re.compile(r"\d+(?:\.\d+)?")  # the figures in a problem's text: not part of its notice's key (Controller.error)
COOL_WAIT_S = 45.0              # a withdrawn pair's final reads wait out a cooldown of the mode's client this long at the most (Controller.cooled)
FAST_BORROW_BELOW = 1000.0      # the rule taker's idle key is still borrowed — for reads — where the reads' own pace is under this a minute (borrow_why)
AUTO_WAIT_S, AUTO_LOOK_S = 120.0, 0.5  # 1.154.64: the first answers waited for to say the key's limits (auto_limits): this long at most, looked at this often
FIRST_PARALLEL = 8              # ...and a fresh listing's client, and each further key's, lets this many requests be in flight at once: a full bucket's
#                                 worth of orders (PredictPacer.BURST) goes out together — with five (PredictApi.PARALLEL) three of them stood a round trip behind
MARKET_FRESH_MS = 15_000        # a window's details read by the discovery this recently are placed on, not read again
MARKET_REUSE_MS = 600_000       # 1.154.2: ...and this recently, for a window starting more than REUSE_NEAR_MS on — one read for all its levels
REUSE_NEAR_MS = 30 * 60_000     #   (its tokens never change; a fee or a status changed meanwhile has the order refused, nothing placed). With
#                                 thousands queued every level waited past MARKET_FRESH_MS and read the market again: 7 reads a window of 7 levels
REREAD_QUEUE_MAX = 200          # 1.154.2: the known windows are not read again while this many levels already wait in the queue — read
#                                 now, their details would be stale by their turn (11-17: 4,229 queued, 8 more read a pass, every one wasted)
DISCOVER_READS = 8              # listed windows with a level still to quote read in one discovery pass, the soonest first (the rest the next pass); each card's next listing is read besides (1.132.2)
FINALS_SAID = 20                # 1.154.54: /preopen says how many withdrawn pairs wait for their final reads once there are this many (finals_line)
REREAD_WAIT_S = 5.0             # 1.154.54: ...and a re-read that has no answer by then ends the pass (the next one asks again): the same loop probes the
#                                 listings, and on 11-26 it stood for an hour and a half in one re-read waiting for a token of the key's (read_final)
SPEED_SPAN_MS = 600_000         # 1.154.57: /preopen's 速度 line — the orders Predict accepted in the last minute and over this long (speed_line)
SPEED_KEPT = 16384              #   ...that many of them kept (ten minutes at 1,600 a minute)
SPEED_FULL = 0.9                #   a key that let through this share of its pace in the last minute is at its pace: only then does the pace bound the speed
SPEED_EPISODE_S = 120.0         #   a 429 with none in this long before it began an episode: its minute's count is where the limit was met (those after a cooldown are not)
# 1.154.58 — /preopen 测速 (Controller.speed_run): where Predict's limit for the mode's key really lies. The user, told Predict allows a
# key 240 requests a minute: "这个加个测速的，检查下最大上限". The key's whole traffic — the mode's own requests and, filling what
# they leave, reads made for the test — is paced a step at a time above what it runs at, each step held long enough for Predict's
# minute to fill, until Predict answers the first 429 or the top is reached
SPEED_TEST_STEPS = (240, 260, 280, 300, 330, 360, 400, 450, 500, 550, 600, 700, 800, 900, 1000)  # requests a minute: the key's pace, a step each
SPEED_TEST_TOP = 400            # ...up to this one unless the command names another
SPEED_TEST_STEP_S = 120.0       # a step holds its pace this long: any two minutes hold one whole minute of Predict's, however it cuts its minutes
SPEED_TEST_STEP_MIN_S = 75.0    # ...or, where the mode's moments leave no stretch that long, as long as they do leave — this at the least (a minute and a
#                                 quarter: what a limit counted over the last sixty seconds needs; one counted by the clock's minutes may let such a step pass)
SPEED_TEST_WINDOW_S = 60.0      # the stretch a count is taken over (Predict's limit is a minute's)
SPEED_TEST_CLEAR_S = 45.0       # a step ends this long, at least, before the mode's next cancel time, its next expected listing and the rule taker's next
#                                 seconds: a 429 stops a client for twenty seconds, and Predict may refuse on to the end of its minute
SPEED_TEST_AFTER_S = 20.0       # ...and begins this long after one of them
SPEED_TEST_WAIT_S = 900.0       # no such stretch in this long: the test ends, saying what it waited for
SPEED_TEST_TOTAL_S = 3600.0     # the whole test, at the most
SPEED_TEST_WORKERS = 8          # the test's reads in flight at the most (its client's own gate: 1,000 a minute at a third of a second each need six)
SPEED_TEST_LEAVE = 2.0          # tokens its reads leave in the key's bucket beyond a low read's (PredictApi.leave): every request of the mode's own goes first
SPEED_TEST_REACHED = 0.95       # a step is held when the key let through this share of its pace over its last minute; less, and the pace was not reached
SPEED_TEST_FAILS = 20           # reads of a step that failed otherwise than by a 429 (timeouts, a 5xx): the test ends
SPEED_TEST_MARGIN = 20          # the pace advised lies this far under the limit found: a cancel may borrow ahead (PredictPacer.BURST), a minute then holds up to 16 more (the bucket from +8 down to −8)
SPEED_TEST_TICK_S = 0.25        # a step looks for a 429 on the key this often
SPEED_LAST: dict = {}           # the last test's outcome — {"at": ms, "line": ..., "text": ...} — kept across the controller's restarts (a changed setting makes a new one)
FINALS_YIELD_S = 5.0            # 1.154.54: a withdrawn order's late final read waits while a pair is being placed or a known window re-read — this long
FINALS_YIELD_STEP_S = 0.05      #   at the most, looking again this often (Controller.behind_placements)
ALLOWANCE_MS = 60_000           # the exchange allowance is read again this often, not before every pair
# 1.155.32 (the owner picked it, 12-17, after an outside analysis of the queue): a placement that found the kept reading past
# ALLOWANCE_MS waited for a chain read (an eth_call to BSC_RPC_URL's node) before it signed — the first pair of nearly every
# listing, the reads coming only with placements — and with the node out of reach the read failed, and so did every placement
# (ERROR_RETRY_MS on, again and again) until it was back. A reading no older than this that covers the pair is placed on as it
# is, a fresh one read beside it (allowance_refresh); none kept, an older one, or one short of the pair: read and waited for
ALLOWANCE_STALE_MS = 30 * 60_000
PROBE_HOURS = 2.0      # /preopen probe: the quarters of the next this many hours, each card's at most PROBE_PER_CARD — five cards over a day
PROBE_PER_CARD = 8     # were hundreds of reads, and the commands are answered one after another (1.130.6)
PROBE_BUDGET_S = 15.0  # ...and this long at most: what is left is said, not read


async def probe(api: Any, config: Any, settings: Settings, now_ms: int, hours: float = PROBE_HOURS) -> list[str]:
    """The next hours' windows, read as the discovery reads them: listed or not, the details' trading status, the fields the
    discovery needs that are missing, whether it would be placed and why not — run before switching on, and to see whether
    a card is listed under the slug the bot expects. Bounded (PROBE_PER_CARD a card, two reads at a time, PROBE_BUDGET_S)."""
    hm = lambda ms: when(ms, now_ms)
    lines = [f"开盘前预挂探测（只读；设置：{'、'.join(sorted(settings.markets)) or '没选卡'}，{levels_text(settings)}，"
             f"提前 {settings.ahead_minutes} 分钟内，不足 {settings.entry_cutoff} 秒不挂；只看 {hours:g} 小时内、每张卡最近 {PROBE_PER_CARD} 场）"]
    per_card: dict[str, int] = {}
    picked = []
    for rolling, start in window_starts(now_ms, config, dataclasses.replace(settings, ahead_minutes=max(3, int(hours * 60)))):
        if per_card.get(rolling.key, 0) < PROBE_PER_CARD:
            per_card[rolling.key] = per_card.get(rolling.key, 0) + 1
            picked.append((rolling, start))
    if not picked:
        lines.append(f"{hours:g} 小时内没有要看的场次（不在交易时段"
                     + (f"，或在每天不挂的 {core.day_spans_text(settings.off_hours)} 里" if settings.off_hours else "") + "）")  # (1.155.48)
    gate = asyncio.Semaphore(2)
    deadline = time.monotonic() + PROBE_BUDGET_S
    failures: dict[str, int] = {}

    async def one(rolling: Any, start: int) -> str:
        slug = window_slug(rolling, start)
        async with gate:
            if time.monotonic() > deadline:
                return f"{slug}（{hm(start)}）：没问（探测限 {PROBE_BUDGET_S:g} 秒）"
            if failures.get(rolling.key, 0) >= 2:
                return f"{slug}（{hm(start)}）：没问（{rolling.key} 连续读取失败）"
            try:
                market = await category_market(api, slug)
            except Exception as error:
                failures[rolling.key] = failures.get(rolling.key, 0) + 1
                return f"{slug}（{hm(start)}）：读取失败：{core.clean_error(error) or type(error).__name__}"
        if market is None:
            return f"{slug}（{hm(start)}）：还没发布"
        why = candidate_problem(market, now_ms, config, settings)
        missing = [f for f in LISTING_FIELDS if f not in market]
        return (f"{slug}（{hm(start)}）：{'会挂' if not why else '不挂：' + why}；状态 {market.get('status') or '缺失'} / 交易状态 "
                f"{market.get('tradingStatus') or '缺失'}；缺字段：{'、'.join(missing) if missing else '无'}"
                + ("；分类应答自带下单字段" if market.get("_from") == "category" else "；下单字段要另读详情"))
    lines += list(await asyncio.gather(*(one(r, s) for r, s in picked)))
    return lines


# --- 1.155.21: 对账 — the account's fills on Predict against this mode's records, every hour ----------------------------------------
# The owner, 12-10: a check of /export 预挂 against the account's fills on Predict (its public match events, the windows of 12-04 to
# 12-10) found every window the records list right to the cent — and 5 windows of 12-04 15:15–15:25 that Predict filled (8 orders,
# 240 shares, −$55.20) and the records lack. Shown what an automatic check would cost, the owner chose "只提醒、不改账": the account's
# fills read every hour (GET /v1/orders/matches by the account's address: its resting orders' and its takers' alike) and each window,
# once started and its records final, held against them; what Predict filled and the records lack — or record otherwise — said on
# /preopen and once to the administrator. Nothing is written into the records, the review or the stops. Beside it Predict's own
# maker rebates (GET /v1/maker-rebates, the signed-in account's) for the same windows, against the estimate (maker_rebate).
RECONCILE_EVERY_S = 3600              # between reads
RECONCILE_FIRST_S = 300               # the first read this long after a start (the adoption and the first account snapshot first)
RECONCILE_BACK_MS = 32 * 3_600_000    # a start reads back this far: an order rests up to a day before its window starts, and a window
#                                       waits up to RECONCILE_WAIT_MS for its records — those of the hours before a restart judged too
RECONCILE_WHOLE_MS = 25 * 3_600_000   # ...a window's fills are all read once the reads cover this long before its start
RECONCILE_OVERLAP_MS = 20 * 60_000    # a read goes back this much past where the last one stopped (Predict's bounds are exclusive; what it
#                                       lists a little late is read the next pass — a fill or a rebate read twice is one)
RECONCILE_LAG_MS = 2 * 60_000         # ...and stops this long before now
RECONCILE_SETTLE_MS = 30 * 60_000     # a window is judged this long after its start (its cancel, final reads and give-up are done by then)
RECONCILE_WAIT_MS = 6 * 3_600_000     # ...one whose records are still not final is judged as they stand this long after its start
RECONCILE_PAGES = 200                 # pages a read at most (12-03..12-10: 2,127 events in the busiest 26 hours, 46 an hour on average);
#                                       a read with more is not taken in at all, and read again the next hour
RECONCILE_PAGE = 50                   # match events a page: each carries its market whole (150 a page: 1.4–1.9 MB, 21 ms of parsing on the
#                                       event loop; 50: a third of it)
RECONCILE_REBATE_PAGE = 150           # rebate rows a page (small ones: Predict's largest page)
RECONCILE_KEEP_MS = 3 * 86_400_000    # a mismatch stays listed (and is told once) this long
RECONCILE_SHOW = 5                    # mismatches named on /preopen and in a notice
RECONCILE_TOL = 0.01                  # shares within this are the same figure
RECONCILE_TOLD_KEY = "reconcile_told"  # the ledger's kept value: the mismatches told already (their key -> when), across starts
RECONCILE_NOTE_KEY = "preopen:reconcile"  # the notice's key (LiveBot.LIVE_NOTE_MUST: said whatever LIVE_NOTIFY says)


def wei_units(raw: Any) -> float:
    """An amount or a price as Predict's API gives it: an integer is in wei (10^18 a unit — the match events' amounts and prices,
    the rebates'), a decimal plain."""
    text = str(raw if raw is not None else "").strip()
    try:
        return int(text) / 10 ** 18 if text.lstrip("-").isdigit() else float(text or 0)  # (int / int: rounded once, exactly)
    except (TypeError, ValueError):
        return 0.0


def iso_ms(text: Any) -> int:
    """An API time (ISO 8601) in ms; 0 for none."""
    try:
        return int(dt.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00")).timestamp() * 1000)
    except (TypeError, ValueError):
        return 0


def own_fills(events: Iterable[dict], account: str) -> list[dict]:
    """The account's fills in match events (GET /v1/orders/matches): one for each entry the account signed, the taker's or a
    maker's — its order's hash (lower case), the market's category slug (a window's slug) and id, the outcome's index set, a buy
    or a sell, the shares and the order's price, the transaction (lower case), when it executed, and its key (the transaction,
    its taker's order, the entry's place: the same fill read twice is one)."""
    who = str(account or "").lower()
    out = []
    for m in events:
        if not isinstance(m, dict) or not who:
            continue
        market, taker = m.get("market") or {}, m.get("taker") or {}
        tx = str(m.get("transactionHash") or "").lower()
        base = f"{tx}|{str(taker.get('hash') or '').lower()}|{taker.get('amount') or ''}"
        at = iso_ms(m.get("executedAt"))
        for n, x in enumerate([taker, *(m.get("makers") or [])]):
            if not isinstance(x, dict) or str(x.get("signer") or "").lower() != who:
                continue
            out.append({"key": f"{base}|{n}", "hash": str(x.get("hash") or "").lower(), "window": str(market.get("categorySlug") or ""),
                        "market": str(market.get("id") or ""), "index": int((x.get("outcome") or {}).get("indexSet") or 0),
                        "buy": str(x.get("quoteType") or "").lower() != "ask", "shares": wei_units(x.get("amount")),
                        "price": wei_units(x.get("price")), "tx": tx, "at": at})
    return out


def own_fills_v2(events: Iterable[dict], account: str, windows: dict[str, str]) -> list[dict]:
    """1.155.38: the account's fills on Predict's new protocol (GET /v2/orders/matches: an OrderMatch each — marketId, transactionHash,
    executedAt, its taker and makers, each leg's signer, hash, side BID / ASK, positionId, amount, price) in own_fills' shape. A match
    names no category: the window is the one this mode's records place its market in (``windows``: market id -> window slug), "" for a
    market of none of them (another strategy's). The outcome's index set from its positionId (its last byte is the outcome's place:
    Yes / Up 0, No / Down 1)."""
    who = str(account or "").lower()
    out = []
    for m in events:
        if not isinstance(m, dict) or not who:
            continue
        taker, market = m.get("taker") or {}, str(m.get("marketId") or "")
        tx = str(m.get("transactionHash") or "").lower()
        base = f"{tx}|{str(taker.get('hash') or '').lower()}|{taker.get('amount') or ''}"
        at = iso_ms(m.get("executedAt"))
        for n, x in enumerate([taker, *(m.get("makers") or [])]):
            if not isinstance(x, dict) or str(x.get("signer") or "").lower() != who:
                continue
            try:
                index = (int(str(x.get("positionId") or "0")) & 0xFF) + 1
            except (TypeError, ValueError):
                index = 0
            out.append({"key": f"v2|{base}|{n}", "hash": str(x.get("hash") or "").lower(), "window": windows.get(market, ""),
                        "market": market, "index": index, "buy": str(x.get("side") or "").upper() != "ASK",
                        "shares": wei_units(x.get("amount")), "price": wei_units(x.get("price")), "tx": tx, "at": at})
    return out


def rebate_rows(rows: Iterable[dict], in_usdt: bool) -> list[dict]:
    """Predict's maker rebates (GET /v1/maker-rebates): each its transaction (lower case: the fill's own — Predict pays the rebate
    in the trade), its worth — USDT as paid, outcome shares at the price Predict gives with them — when, and its key (a row read
    twice is one)."""
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        amount, tx = wei_units(r.get("amount")), str(r.get("transactionHash") or "").lower()
        out.append({"key": f"rebate|{tx}|{r.get('takerFeeTokenId') or ''}|{r.get('amount') or ''}|{r.get('tokenId') or ''}|{int(in_usdt)}",
                    "tx": tx, "worth": amount if in_usdt else amount * wei_units(r.get("price")), "at": iso_ms(r.get("createdAt"))})
    return out


def judge_window(fills: list[dict], rows: list[dict], others: set[str]) -> dict:
    """One window's fills on Predict (own_fills, every one of them: the reads cover the window whole) against its records
    (Ledger.window_rows, every level and attempt): {"found": what does not match, "ok": the orders that do, "alone": the fills left
    to another strategy (``others``: the model trader's and the rule taker's orders' hashes), "txs": the transactions of the fills
    of this mode's orders (their rebates: Reconcile)}.

    A fill is this mode's when its order's hash is one a record's order carries (its own, or Predict's answer at the placement:
    api_hash) — "shares" when the record has another figure. A buy whose hash no record learned is matched to a record of the
    window that quoted that side at that price and holds no fill of Predict's ("twin": the 12-04 15:15–15:25 kind, an order the
    records end as never placed); a fill neither is "unknown" — in no record of this bot's (a manual order, or a record lost). A
    record's fill that Predict does not show is "missing"."""
    orders, by_hash = [], {}
    for p in rows:
        for side, o in (p.get("orders") or {}).items():
            if not isinstance(o, dict):
                continue
            orders.append((p, side, o))
            for digest in {str(o[k]).lower() for k in ("hash", "api_hash") if o.get(k)}:
                by_hash.setdefault(digest, []).append((p, side, o))  # (two holders of one hash: a cloned record — the first one's figure, as Ledger.holder)
    got: dict[str, list[dict]] = {}
    for f in fills:
        got.setdefault(f["hash"], []).append(f)
    found, ok, alone, used, txs = [], 0, 0, set(), set()

    def miss(kind: str, f: dict, shares: float, p: dict | None, side: str, o: dict | None) -> dict:
        return {"kind": kind, "key": f"{kind}|{f.get('hash') or ''}|{(o or {}).get('hash') or ''}", "window": f.get("window") or window_of(p or {}),
                "name": str((p or {}).get("name") or f.get("window") or ""), "side": side, "buy": f.get("buy", True),
                "price": round(float(f.get("price") or 0), 4), "predict": round(shares, 4), "recorded": round(float((o or {}).get("filled") or 0), 4),
                "state": str((o or {}).get("state") or ""), "hash": f.get("hash") or str((o or {}).get("hash") or "")}
    rest = []
    for digest, fs in got.items():  # the fills of known orders first: a twin is looked for among the orders none of Predict's fills is of
        shares = sum(f["shares"] for f in fs)
        hit = by_hash.get(digest)
        if hit is None:
            if digest in others:
                alone += len(fs)
            else:
                rest.append((digest, fs, shares))
            continue
        p, side, o = hit[0]
        used.update(id(h[2]) for h in hit)
        txs.update(f["tx"] for f in fs if f.get("tx"))
        if abs(shares - float(o.get("filled") or 0)) > RECONCILE_TOL:
            found.append(miss("shares", fs[0], shares, p, side, o))
        else:
            ok += 1
    for digest, fs, shares in rest:
        f0 = fs[0]
        twin = None
        if f0.get("buy", True):
            twin = next(((p, side, o) for p, side, o in orders if id(o) not in used and int(o.get("index_set") or 0) == f0["index"]
                         and abs(pair_quote(p)[0] - f0["price"]) < 0.005), None)
        if twin is not None:
            p, side, o = twin
            used.add(id(o))
            found.append(miss("twin", f0, shares, p, side, o))
        else:
            side = next((s for p, s, o in orders if int(o.get("index_set") or 0) == f0["index"]), "")
            found.append(miss("unknown", f0, shares, rows[0] if rows else None, side, None))
    for p, side, o in orders:
        if id(o) not in used and float(o.get("filled") or 0) > RECONCILE_TOL:
            found.append(miss("missing", {"window": window_of(p), "price": pair_quote(p)[0], "hash": str(o.get("hash") or "").lower()}, 0.0, p, side, o))
    return {"found": found, "ok": ok, "alone": alone, "txs": txs}


def mismatch_text(x: dict) -> str:
    """A mismatch (judge_window) in a line."""
    side = {"up": "涨", "down": "跌"}.get(x.get("side") or "", "")
    head = " ".join(s for s in (str(x.get("name") or x.get("window") or ""), side, core.cents(float(x.get("price") or 0))) if s)
    if x["kind"] == "shares":
        return f"{head}：Predict 成交 {x['predict']:g} 份，记录 {x['recorded']:g} 份"
    if x["kind"] == "twin":
        return f"{head}：Predict 成交 {x['predict']:g} 份，单号和记录里这一档的对不上（记录记了 {x['recorded']:g} 份，状态 {x['state'] or '没写'}）"
    if x["kind"] == "missing":
        return f"{head}：记录有成交 {x['recorded']:g} 份，Predict 上这张单没有成交"
    sold = "" if x.get("buy", True) else "卖出 "
    return f"{head}：Predict {sold}成交 {x['predict']:g} 份，这张单不在本程序的任何记录里（手动下的，或者记录丢了）"


class Reconcile:
    """对账 (1.155.21): the account's fills on Predict, read every hour, held against this mode's records window by window, and
    Predict's own maker rebates for those fills beside the estimate. Reports only: nothing it finds changes a record, the review or
    a stop."""
    def __init__(self, ctl: Any) -> None:
        self.ctl = ctl
        self.pending: dict[str, list[dict]] = {}   # window slug -> the account's fills on it, not judged yet
        self.seen: dict[str, int] = {}             # a fill's or a rebate's key -> when (the reads overlap)
        self.read_from = 0                         # the fills are read without a gap from here (ms) ...
        self.read_to = 0                           # ... to here
        self.rebate_to = 0                         # Predict's rebates read up to here
        self.rebate_error = ""
        self.rebate_tx: dict[str, list[float]] = {}  # a transaction -> [Predict's rebates in it, when]: those not of a judged window yet
        self.tx_judged: dict[str, dict] = {}       # a judged window's fills' transactions -> its entry in judged (a rebate read late joins it)
        self.judged: collections.deque = collections.deque(maxlen=5000)  # {"at", "window", "ok", "estimate", "paid"} a window judged
        self.done: dict[str, int] = {}             # the windows judged or passed over -> their start
        self.found: list[dict] = []                # what did not match, the newest last (RECONCILE_KEEP_MS)
        self.alone = 0                             # fills left to another strategy since the start
        self.error = ""
        self.last_ms = 0
        told = ctl.ledger.kept(RECONCILE_TOLD_KEY)
        self.told: dict[str, int] = {str(k): int(v) for k, v in told.items()} if isinstance(told, dict) else {}

    def account(self) -> str:
        """The account the orders are made for (live.Wallet.maker: the Predict account, else the signing wallet)."""
        return str(getattr(getattr(getattr(self.ctl.owner, "live", None), "wallet", None), "maker", "") or "")

    async def pages(self, path: str, query: dict, size: int, signed: bool = False) -> tuple[list[dict], bool]:
        """Every page of a list, read on the mode's own key (RECONCILE_PAGES at most): (its rows, whether its end was reached)."""
        rows, cursor = [], ""
        for _ in range(RECONCILE_PAGES):
            url = f"{path}?{core.urllib.parse.urlencode({**query, 'first': size, **({'after': cursor} if cursor else {})})}"
            data = await (self.ctl.api.authed("GET", url) if signed else self.ctl.api.call("GET", url))
            page = data.get("data") if isinstance(data, dict) else None
            if not isinstance(page, list):
                raise core.RemoteError(f"Predict 的 {path} 没有返回列表")
            rows.extend(page)
            cursor = str(data.get("cursor") or "")
            if not page or not cursor:
                return rows, True
        return rows, False

    async def run(self, now: int) -> None:
        """One pass: the account's fills since the last read, Predict's rebates likewise, each window due judged, the mismatches not
        told yet told (once)."""
        account = self.account()
        if not account:
            self.error = "不知道 Predict 账户地址，没法对账"
            return
        start = max(self.read_to - RECONCILE_OVERLAP_MS if self.read_to else 0, now - RECONCILE_BACK_MS)
        end = now - RECONCILE_LAG_MS
        events, whole = await self.pages("/orders/matches", {"signerAddress": account, "executedAfter": start, "executedBefore": end},
                                         RECONCILE_PAGE)
        if not whole:  # (nothing of it taken: read again whole the next pass)
            self.error = f"要读的成交超过 {RECONCILE_PAGES * RECONCILE_PAGE:,} 笔，这次没读完，下个小时再读"
            return
        fills = own_fills(events, account)
        if self.ctl.v2_reads():
            # 1.155.38: Predict's new protocol lists its fills apart (GET /v2/orders/matches, 150 a page at most) — read over the same span,
            # whole or the pass is read again whole next time, each placed in the window its market's records are of
            events, whole = await self.pages("/v2/orders/matches", {"signerAddress": account, "executedAfter": start, "executedBefore": end},
                                             min(RECONCILE_PAGE, 150))
            if not whole:
                self.error = f"新协议要读的成交超过 {RECONCILE_PAGES * min(RECONCILE_PAGE, 150):,} 笔，这次没读完，下个小时再读"
                return
            fills += own_fills_v2(events, account, self.v2_windows())
        if not self.read_to or start > self.read_to:  # the first read, or one after a gap: the reads cover from here on
            self.read_from = start
        for f in fills:
            if f["key"] not in self.seen:
                self.seen[f["key"]] = f["at"] or now
                self.pending.setdefault(f["window"], []).append(f)
        self.read_to = end
        try:
            await self.read_rebates(now)
            self.rebate_error = ""
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.rebate_error = core.clean_error(error) or type(error).__name__
        self.judge(now)
        self.prune(now)
        self.last_ms, self.error = now, ""
        self.tell(now)

    async def read_rebates(self, now: int) -> None:
        """Predict's maker rebates since the last read (the signed-in account's), each joined to the window its fill is of."""
        start = max(self.rebate_to - RECONCILE_OVERLAP_MS if self.rebate_to else 0, now - RECONCILE_BACK_MS)
        end = now - RECONCILE_LAG_MS
        for in_usdt in (True, False):
            rows, whole = await self.pages("/maker-rebates", {"fee_in_collateral": "true" if in_usdt else "false",
                                                              "occurred_after": start, "occurred_before": end}, RECONCILE_REBATE_PAGE, signed=True)
            if not whole:
                raise core.RemoteError(f"返佣记录超过 {RECONCILE_PAGES * RECONCILE_REBATE_PAGE:,} 条，这次没读完")
            alike: collections.Counter = collections.Counter()
            for r in rebate_rows(rows, in_usdt):
                # rows alike in every field within one read are each a rebate (two of the account's orders filled alike in one trade:
                # Predict's rows carry no place of their own); read again by an overlapping read, the same ones
                alike[r["key"]] += 1
                key = f"{r['key']}#{alike[r['key']]}"
                if key in self.seen:
                    continue
                self.seen[key] = r["at"] or now
                entry = self.tx_judged.get(r["tx"])
                if entry is not None:  # (its window judged before Predict listed it)
                    entry["paid"] += r["worth"]
                else:
                    held = self.rebate_tx.setdefault(r["tx"], [0.0, 0])
                    held[0] += r["worth"]
                    held[1] = max(held[1], r["at"] or now)
        self.rebate_to = end

    def v2_windows(self) -> dict[str, str]:
        """1.155.38: the market id -> window slug of this mode's records on Predict's new protocol (own_fills_v2: a /v2 match names its
        market alone)."""
        return {str(p.get("market_id") or ""): window_of(p) for p in list(self.ctl.ledger.rows.values()) if pair_v2(p) and p.get("market_id")}

    def other_hashes(self) -> set[str]:
        """The model trader's and the rule taker's orders' hashes (LiveBot.live_other_hashes): their fills are theirs."""
        get = getattr(self.ctl.owner, "live_other_hashes", None)
        try:
            return set(get()) if callable(get) else set()
        except Exception:
            return set()

    def candidates(self, now: int) -> set[str]:
        """The windows a record of which has a fill, started RECONCILE_SETTLE_MS to RECONCILE_WAIT_MS (and an hour) ago: judged even
        with no fill of Predict's read on them (a record's fill Predict does not show)."""
        ledger = self.ctl.ledger
        if not ledger.in_step():
            ledger.reindex()
        lo, hi = now - RECONCILE_WAIT_MS - 3_600_000, now - RECONCILE_SETTLE_MS
        return {window_of(p) for p in list(ledger.filled.values()) if lo <= int(p.get("start_ms") or 0) <= hi}

    def judge(self, now: int) -> None:
        """Each window due — started RECONCILE_SETTLE_MS ago with every order of its records at its final word, or RECONCILE_WAIT_MS
        ago whatever they show — and read whole (the reads began RECONCILE_WHOLE_MS before its start): judge_window. A window with
        no record of this mode's is another strategy's; one that began too soon after the reads did is passed over."""
        others: set[str] | None = None
        ledger = self.ctl.ledger
        for window in sorted((set(self.pending) | self.candidates(now)) - set(self.done)):
            rows = ledger.window_rows(window)
            if not rows:
                self.alone += len(self.pending.pop(window, ()))
                continue
            begin = min(int(p.get("start_ms") or 0) for p in rows)
            if begin - RECONCILE_WHOLE_MS < self.read_from:  # (its orders may have filled before the reads began)
                self.pending.pop(window, None)
                self.done[window] = begin
                continue
            final = all(o.get("state") in NEVER_PLACED or o.get("state") == "final"
                        for p in rows for o in (p.get("orders") or {}).values() if isinstance(o, dict))
            if now < begin + RECONCILE_SETTLE_MS or (not final and now < begin + RECONCILE_WAIT_MS):
                continue
            if others is None:
                others = self.other_hashes()
            verdict = judge_window(self.pending.pop(window, []), rows, others)
            self.alone += verdict["alone"]
            for x in verdict["found"]:
                if all(y["key"] != x["key"] for y in self.found):
                    self.found.append({**x, "at": now})
            entry = {"at": now, "window": window, "ok": verdict["ok"], "estimate": sum(pair_rebate(p) for p in rows),
                     "paid": sum(self.rebate_tx.pop(tx, [0.0])[0] for tx in verdict["txs"])}
            for tx in verdict["txs"]:
                self.tx_judged[tx] = entry
            self.judged.append(entry)
            self.done[window] = begin

    def prune(self, now: int) -> None:
        cut = now - RECONCILE_BACK_MS - 3_600_000
        self.seen = {k: at for k, at in self.seen.items() if at >= cut}
        self.rebate_tx = {tx: v for tx, v in self.rebate_tx.items() if v[1] >= cut}
        self.tx_judged = {tx: e for tx, e in self.tx_judged.items() if e["at"] >= now - 2 * core.DAY_MS}
        self.pending = {w: fs for w, fs in self.pending.items() if any(f["at"] >= cut for f in fs)}
        self.done = {w: begin for w, begin in self.done.items() if begin >= now - RECONCILE_WAIT_MS - 3 * 3_600_000}
        self.found = [x for x in self.found if x["at"] >= now - RECONCILE_KEEP_MS]

    def tell(self, now: int) -> None:
        """The mismatches not told yet, in one notice to the administrator (said whatever LIVE_NOTIFY says: LIVE_NOTE_MUST); each told
        once — across starts too (the ledger's kept value) — and said again the next pass when no chat took it."""
        self.told = {k: at for k, at in self.told.items() if at >= now - RECONCILE_KEEP_MS}
        new = [x for x in self.found if x["key"] not in self.told]
        if not new:
            return
        more = f"（共 {len(new)} 处，只列前 {RECONCILE_SHOW} 处，其余见 /preopen）" if len(new) > RECONCILE_SHOW else ""
        text = ("⚠️ 预挂对账：Predict 上的成交和预挂记录对不上" + more + "。只是提醒，记录、复盘和止损都没改：\n"
                + "\n".join("· " + mismatch_text(x) for x in new[:RECONCILE_SHOW]))
        if not self.ctl.notify(text, key=RECONCILE_NOTE_KEY):
            return  # (no chat took it: the next pass says it)
        keys = [x["key"] for x in new]
        for k in keys:
            self.told[k] = now
        self.keep_told()
        back = getattr(self.ctl.owner, "live_note_given_back", None)
        if callable(back):  # (sent, but no chat took it after its tries: untold, said the next pass)
            back(RECONCILE_NOTE_KEY, lambda: self.untell(keys))

    def untell(self, keys: list[str]) -> None:
        for k in keys:
            self.told.pop(k, None)
        self.keep_told()

    def keep_told(self) -> None:
        with contextlib.suppress(Exception):
            self.ctl.ledger.kept(RECONCILE_TOLD_KEY, self.told)

    def line(self, on: bool = True) -> str:
        """/preopen's line: when it last read, the windows of the last day judged and what did not match (the last three days'),
        Predict's rebates for those windows beside the estimate."""
        head = "\n对账（每小时拿 Predict 上这个账户的成交和预挂记录逐张单对，只提醒、不改账）："
        if not on:
            return head + "关（PREOPEN_RECONCILE=off）"
        if not self.last_ms:
            return head + (f"还没对成：{self.error}" if self.error else f"还没对过（启动 {RECONCILE_FIRST_S // 60} 分钟后第一次，之后每小时一次）")
        day = [j for j in self.judged if j["at"] >= self.last_ms - core.DAY_MS]
        text = head + f"{day_hms(self.last_ms, self.ctl.now())} 对过；近 24 小时对了 {len(day)} 场、{sum(j['ok'] for j in day)} 张单"
        if self.found:
            shown = "；".join(mismatch_text(x) for x in self.found[-RECONCILE_SHOW:])
            text += f"，有 {len(self.found)} 处对不上（近 3 天，最近的：{shown}" + ("…" if len(self.found) > RECONCILE_SHOW else "") + "）"
        else:
            text += "，全部对上"
        if day:
            estimate = sum(j["estimate"] for j in day)
            if self.rebate_to and not self.rebate_error:
                text += f"；这些场次的返佣：预估 +${estimate:,.2f}，Predict 实发 +${sum(j['paid'] for j in day):,.2f}（发的份额按 Predict 给的价格折成美元）"
            else:
                text += f"；这些场次的返佣预估 +${estimate:,.2f}" + (f"（Predict 实发的没读成：{self.rebate_error}）" if self.rebate_error else "")
        if self.error:
            text += f"；上次没对成：{self.error}"
        return text


# --- 1.155.60: 指定地址出现就停 — a named account's taker fills in BTC 5-minute stop that card until the owner lifts the stop --------------
# The owner, 2027-01-01: "预挂加个 哪个地址出现，然后BTC 5分钟的预挂就停止". What Predict shows of an address is its fills: the match events
# (GET /v1/orders/matches) name the taker's account and each maker's, and are listed for anyone, by address (signerAddress, and
# isSignerMaker=false for those it took); a resting order names nobody, and the wallet events of this account's own fills say nothing
# of the other side. Measured on Predict's test network (01-01): a match is listed 2.2 to 3.6 s after it executes, the newest first, its
# time to the second; an answer with none is 40 bytes, a match some 4 kB (its market whole); a round trip 142 ms at the median. So each
# address is asked for once a second, on a client of this mode's key that nothing else goes out on (its slots and its cooldown its own:
# a 429 there holds no order and no cancel back) — and what it took a moment ago is past saving. What is saved is what comes after.
# Shown that, the owner chose: a fill it takes from anyone counts (吃任何人的单都算), and the card stays stopped until lifted by hand
# (停到我手动恢复).
# Stopped, the card's rounds that start within PREOPEN_BTC5_WATCH_MINUTES are withdrawn and not quoted (Controller.watch_stops,
# check_watch): of thirty days of the card's own fills, 99.3% of the shares were filled within ten minutes of the start. So is every
# round up to the farthest one the address took in (the stop's ``far``): where it is, and all that starts sooner. The later rounds rest
# on with their places in the queue, each withdrawn as it comes that near. The minutes' default is the most there are — every round
# (Watch.every_round; the owner's choice of 01-01, shown both: 全部撤掉): nothing of the card rests while it is stopped, the soonest
# rounds going first, and at the resume every order is placed and queues anew. A level one side of which has filled whole rests on with
# the other: all that can still be taken of it makes the pair (a hedge — nothing is added to what is at risk). The stop is kept with
# the ledger (a start finds it) and is the owner's to lift: 恢复 BTC 5 分钟 on the control page, /preopen resume, or the switch off.
# A take while nothing of the card's is near — no order of it resting or on its way in a round that starts within WATCH_ARM_MIN_MS (or
# the minutes set, when more), nor in the round taken in — stops nothing (Controller.watch_armed): the weekend's pause, the mode paused,
# the card at its loss line. A stop only the owner lifts would be found on Monday, two days old, over a take that touched nothing; it
# is counted and said (``spared``). Predict not answering is no stop either — the card is quoted on, and the owner told once no poll
# has been answered for WATCH_FAIL_TELL_S.
# 1.155.62 — lifted by itself (PREOPEN_BTC5_WATCH_RESUME_MINUTES). The owner, 01-02, shown the live bot's own line — the address watched had
# taken 1,703 orders in the card's rounds in under two and a half hours of a weekend night, so a stop only the owner lifts would hold
# the card most of the week —: "加自动恢复选项". With so many minutes set (0, the default: as before) a stop is lifted once every address
# watched is known to have taken nothing in the card's rounds for that long (Watch.quiet, auto_resume): from its last take seen, each
# later one beginning the count anew. Known — the lists read up to there with nothing left out: the time a list is not answered is
# not quiet, and what was taken meanwhile is read once it answers. What an address takes after that stops the card again.
WATCH_KEY = "btc5_watch"          # the ledger's kept value: {"hit": the stop in force or None, "since": {address: from when its fills count}}
WATCH_EVERY_S = 1.0               # an address is asked for this often (stopped too: a round it takes in farther off than any before goes as well)
WATCH_TICK_S = 0.1                # the loop's own step
WATCH_LIFT_ARM_MS = 60_000        # 1.155.62: for this long after a stop lifted by itself a take stops the card again, nothing of it on the book yet (Watch.lift_undone)
WATCH_LIFT_KEEP_MS = 600_000      # ...and the lift's moment is kept this long: nothing of before it is read any later (WATCH_RESTART_BACK_MS, a deep read, a slow listing)
WATCH_TIMEOUT_S = 4               # a request's timeout: one Predict leaves unanswered is not waited for as a placement's read is
WATCH_POLL_S = 8.0                # ...and a whole poll's, its wait for the key's pace included
WATCH_SHARE = 0.15                # ...or less often: all its polls a minute are this share at the most of the pace they draw from (Watch.pace_every)
WATCH_EVERY_MAX_S = 60.0          # ...but this often at the least
WATCH_PAGE = 100                  # match events a request (Predict: 1 to 150; each carries its market whole, some 4 KB)
WATCH_PAGES = 6                   # ...and requests a poll at the most: every page of the span read back (600: a take a second over ten minutes unanswered)
WATCH_OVERLAP_MS = 15_000         # a poll reads back this far before the last one at the least: a match is listed seconds late, and not in order
WATCH_OVERLAP_MAX_MS = 120_000    # ...and at the most, where matches were seen later than a third of that (Watch.overlap_ms)
WATCH_DEEP_POLLS = 10             # ...and one poll in so many reads what is older than its span too, that far back (Watch.read_older)
WATCH_FAR_MS = 86_400_000 + 600_000  # no round the address took in counts as farther ahead than this (a day: what is listed, and a little)
WATCH_RESTART_BACK_MS = 300_000   # a start counts what an address took this long before it at the most (a redeploy's gap; nothing older stops the card)
WATCH_FAIL_TELL_S = 60.0          # no poll answered for this long: the owner told, and again once one is
WATCH_FAIL_NEAR_S = 10.0          # ...and the lists not answered for this much less are named in the same notice
WATCH_BACKOFF_S = (2.0, 30.0)     # after a poll that failed: this long, doubling up to that
WATCH_REFUSED_S = (20.0, 600.0)   # ...and after one Predict refused (a 429: the watch's own — Controller.watch_api)
WATCH_TELL_AGAIN_S = 30.0         # the stop's notice, when no chat took it, is said again this often till one does
WATCH_STAMP_HALF_MS = 500         # Predict's time of a match is to the second (its block's): the middle of that second is gone by
WATCH_SEEN = 3000                 # the matches remembered (each poll reads the last seconds again: WATCH_OVERLAP_MS)
WATCH_LAGS = 100                  # how long after it executed a match was first seen: the last so many
WATCH_LOOKUPS = 5                 # a new-protocol match names its market by id alone: so many of them looked up a poll
WATCH_OWING = 200                 # ...so many matches kept while theirs is not known (a feed)
WATCH_OWING_S = 120.0             # ...each for this long, then given up and said
WATCH_LOST_SAID_S = 600.0         # ...for this long
WATCH_KNOWN_RETRY_S = 10.0        # whether Predict lists the address at all, left unanswered: asked again this often
WATCH_WINDOWS = 4000              # ...and remembered
WATCH_KNOWN_S = 600.0             # an address with no match at all on Predict is asked about again this often (a typo — or an account that has not traded yet)
WATCH_SAVE_S = 30.0               # what the address took since the stop (a count, the last time) is written this often at the most
WATCH_ARM_MIN_MS = 600_000        # a take stops the card while an order of it rests (or is on its way) in a round this near at the least
WATCH_NOTE_KEY = "preopen:watch"  # its notices' keys begin so (LiveBot.LIVE_NOTE_MUST_AS: said whatever LIVE_NOTIFY says)
WATCH_RESUME = "控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume"


def short_address(address: str) -> str:
    """0x1234…abcd."""
    return f"{address[:6]}…{address[-4:]}" if len(address) > 12 else address


def watch_event(row: Any, address: str, windows: Mapping[str, str] | None = None) -> dict | None:
    """A match event as the watch goes by it — GET /v1/orders/matches', which carries its market; with ``windows`` (market id -> category
    slug) /v2's, which names the market by id alone (its window None while that id is not known). None for one ``address`` did not take:
    asked for with isSignerMaker=false, and looked at all the same — a filter Predict left out of an answer must stop nothing. ``makers``:
    the maker orders it took from, each its hash (lower case) and the shares this match took of it. An entry's amount is that, not its
    order's size (own_fills reads it so; Predict's testnet, 01-01: one maker order in two matches, 4.9 shares in each) — and is gone by
    only where the entries add up to what the match filled: () for a match whose entries do not, or one of which names no order."""
    if not isinstance(row, dict):
        return None
    taker = row.get("taker") if isinstance(row.get("taker"), dict) else {}
    executed = iso_ms(row.get("executedAt"))
    if str(taker.get("signer") or "").lower() != address or not executed:
        return None
    tx = str(row.get("transactionHash") or "").lower()
    if windows is None:
        market = row.get("market") if isinstance(row.get("market"), dict) else {}
        head, market_id, window = "", str(market.get("id") or ""), str(market.get("categorySlug") or "")
    else:
        head, market_id = "v2|", str(row.get("marketId") or "")
        window = windows.get(market_id)
    makers = row.get("makers") if isinstance(row.get("makers"), list) else []
    took = tuple((str(x["hash"]).lower(), wei_units(x.get("amount"))) for x in makers if isinstance(x, dict) and x.get("hash"))
    filled = wei_units(row.get("amountFilled") if row.get("amountFilled") is not None else taker.get("amount"))
    sound = bool(took) and len(took) == len(makers) and filled > 0 and abs(sum(q for _, q in took) - filled) <= 1e-9 * max(1.0, filled)
    return {"key": f"{head}{tx}|{str(taker.get('hash') or '').lower()}|{taker.get('amount') or ''}", "executed": executed, "window": window,
            "market": market_id, "tx": tx, "shares": wei_units(taker.get("amount") if taker.get("amount") is not None else row.get("amountFilled")),
            "makers": took if sound else ()}


def whole_side_filled(pair: dict) -> bool:
    """Whether one side of a pair has filled whole: what rests of the pair is then the other side of that fill alone — taken, it makes
    the pair (two sides for less than a dollar between them), and adds nothing to what is at risk. A side filled in part is not that: the
    rest of it can still be taken, and as much of the other side would stand alone. By the record's own figures: what this account's reads
    have shown (Watch.took_whole: what a watched address's own matches say it took, seconds before those reads)."""
    shares = pair_quote(pair)[1]
    return shares > 0 and any(float(o.get("filled") or 0) >= shares - 1e-9 for o in (pair.get("orders") or {}).values())


class Watch:
    """指定地址出现就停 (1.155.60): the addresses of PREOPEN_BTC5_WATCH_ADDRESSES asked for once a second; the first order one of them takes in a
    BTC 5-minute round stops that card (``hit``) until the owner lifts the stop (resume). It holds no order back by itself: the
    controller goes by ``hit`` (watch_stops: what is not quoted; check_watch: what is withdrawn)."""
    def __init__(self, ctl: Any) -> None:
        self.ctl = ctl
        kept: Any = None
        with contextlib.suppress(Exception):  # (a value kept that does not read: as none — the switch and the addresses are the settings')
            kept = ctl.ledger.kept(WATCH_KEY)
        kept = kept if isinstance(kept, dict) else {}
        hit = kept.get("hit")
        self.hit: dict | None = dict(hit) if isinstance(hit, dict) and hit.get("at") else None  # the stop in force: when, which address, what it took
        now = ctl.now()
        if self.hit is not None and int(self.hit.get("far") or 0) > now + WATCH_FAR_MS:
            self.hit["far"] = now + WATCH_FAR_MS  # (no round is listed farther ahead: take)
        self.since: dict[str, int] = {}  # address -> its fills count from here on (ms): when it was first watched, or the last resume
        with contextlib.suppress(Exception):
            self.since = {str(a).lower(): min(int(ms), now) for a, ms in (kept.get("since") or {}).items()}
        # ...and, since this start, from here: nothing of before WATCH_RESTART_BACK_MS, nor (stopped) what was counted already — the second
        # after the last one counted: a match is dated by its second, and one of that very second is gone by as counted (take)
        known = int((self.hit or {}).get("last") or 0)
        self.floor: dict[str, int] = {a: max(ms, now - WATCH_RESTART_BACK_MS, known + 1000 if known else 0) for a, ms in self.since.items()}
        # A list of an address's matches — Predict's own ("v1") and, while this mode reads that protocol, the new one's ("v2") — is a feed:
        # (address, which). Each is asked, answered, found unanswered and told of by itself (the independent review, 01-01: one address not
        # answered went unsaid while another was; the new protocol's list failing was no failure at all, and its 429 slowed the other's polls)
        self.began: dict[tuple, float] = {}          # feed -> since when an answer of it is waited for (monotonic): every feed there is
        self.from_: dict[tuple, int] = {}            # feed -> nothing of before this is read on it (ms: a list first read while the bot runs)
        self.polled: dict[tuple, int] = {}           # feed -> when its last answered poll began (ms): the next reads back from there
        self.deep_at: dict[tuple, float] = {}        # feed -> when what is older than its span was last asked for (monotonic): read_older
        self.asking: dict[tuple, asyncio.Task] = {}  # feed -> its poll under way
        self.next_at: dict[tuple, float] = {}        # feed -> its next poll not before this (monotonic)
        self.wait: dict[tuple, float] = {}           # feed -> the pause after its last failed poll (WATCH_BACKOFF_S)
        self.answered: dict[tuple, float] = {}       # feed -> when its last poll was answered (monotonic)
        self.errors: dict[tuple, str] = {}           # feed -> why its last poll failed (none once one is answered)
        self.dark_told: set[tuple] = set()           # the feeds the owner was told are not answered
        self.fail_tried = -1e9                       # ...when that was last tried (monotonic)
        self.over: dict[tuple, int] = {}             # feed -> the matches of its last poll, where that read WATCH_PAGES full pages (more were left)
        self.over_told: set[tuple] = set()           # ...and those the owner was told of
        self.owing: dict[tuple, dict[str, list]] = {}  # new protocol: feed -> match key -> [the match, since when] while its market is not known
        self.lost: dict[tuple, tuple[int, float]] = {}  # ...and those given up after WATCH_OWING_S: how many, when the last
        self.lookup_error = ""                       # why the last market look-up failed ("" once one answers)
        self.fault = ""                              # a fault of the loop's own turn (Controller.watch_loop)
        self.every = WATCH_EVERY_S                   # how often a feed is asked now (pace_every)
        self.newest: dict[str, int] = {}             # address -> when the newest match of it seen here executed
        self.seen: dict[str, int] = {}               # a match's key -> when it executed (the oldest first)
        self.tell_tried = time.monotonic()           # the stop's own notice, while no chat has taken it (hit["told"])
        self.lags: collections.deque = collections.deque(maxlen=WATCH_LAGS)  # ms from a match's execution to its being seen here (kept: save)
        with contextlib.suppress(Exception):
            self.lags.extend(int(ms) for ms in kept.get("lags") or ())
        self.known: dict[str, int | None] = {}       # address -> when its latest match of any kind executed (None: Predict lists none)
        self.known_at: dict[str, float] = {}         # ...and when that was asked (monotonic)
        self.unknown_told: set[str] = set()          # the addresses told of as having no match at all
        self.windows: dict[str, str] = {}            # new protocol: market id -> category slug ("" for one that has none)
        self.windows_at = -1e9                       # ...when this mode's own records were last read into it (monotonic)
        self.pulling: asyncio.Task | None = None     # the withdrawal of the near rounds under way (Controller.check_watch)
        self.spared: list[int] = [0, 0]              # takes seen with nothing of the card's near (Controller.watch_armed): how many, the last one's time
        self.took: dict[str, dict[str, float]] = {}  # a maker order's hash -> what each match of a watched address took of it, by the match (took_whole)
        self.polls = 0                               # polls answered since this start
        self.unsure = 0                              # 1.155.62: when the latest match that could not be judged executed, or was left unread (ms: quiet)
        self.lifted: tuple[str, str] | None = None   # ...a stop lifted by itself whose notice no chat took: its words and key (told again from turn)
        # ...and when the last stop was lifted by itself (ms; 0: none, or long ago — lift_undone). Both kept (save: the independent review,
        # 01-02): a controller made anew in the seconds after a lift reads the same lists, and a notice no chat took is still owed
        self.lift_at = 0
        with contextlib.suppress(Exception):
            self.lift_at = min(int(kept.get("lift") or 0), now)
            told = kept.get("lifted")
            if self.hit is None and isinstance(told, (list, tuple)) and len(told) == 2 and all(isinstance(x, str) and x for x in told):
                self.lifted = (told[0], told[1])
        self.dirty, self.saved_at = False, 0.0

    # --- what is set ----------------------------------------------------------------------------------------------------------------
    def settings(self) -> Any:
        return Settings.from_config(self.ctl.owner.config)  # (as they are at each look: a change of them starts nothing again)

    def on(self) -> bool:
        """Whether the switch is on (PREOPEN_BTC5_WATCH; read only while the card has settings of its own: core.PreopenSettings.from_env)."""
        return bool(getattr(self.settings(), "watch", False))

    def holding(self) -> bool:
        """Whether a stop is in force: one tripped (or found kept at a start) and the switch on. A stop kept from a run whose switch was turned
        off while no controller ran (the variable changed, a redeploy) holds nothing and withdraws nothing: turn lifts it (off) and says so
        (the independent review, 01-01: six orders went with the stop's reason before that notice)."""
        return self.hit is not None and self.on()

    def quoted(self) -> bool:
        """...and the card among those this mode quotes: nothing is asked for a card that is not."""
        return core.PREOPEN_WATCH_CARD in self.ctl.settings.markets

    def near_ms(self) -> int:
        return int(getattr(self.settings(), "watch_minutes", core.PREOPEN_WATCH_MIN)) * 60_000

    def every_round(self) -> bool:
        """The minutes set are the most there are (PREOPEN_WATCH_MIN_MAX: the default — the owner's choice of 01-01, 全部撤掉): a stop holds
        every round the mode quotes, none of which starts farther ahead than that (Settings.ahead_minutes: a day at the most). None rests
        on, and the words say 全部场次 where they would say 开场前 1440 分钟以内的场次."""
        return self.near_ms() >= core.PREOPEN_WATCH_MIN_MAX * 60_000

    def far_ms(self) -> int:
        """While stopped: the start of the farthest round the address was seen to take in (0: not stopped)."""
        return int((self.hit or {}).get("far") or 0)

    def resume_ms(self) -> int:
        """PREOPEN_BTC5_WATCH_RESUME_MINUTES (1.155.62) in ms: how long every watched address must have taken nothing in the card's rounds for a
        stop to be lifted by itself; 0 — the default — for a stop the owner alone lifts."""
        return max(0, int(getattr(self.settings(), "watch_resume_minutes", 0) or 0)) * 60_000

    def until_words(self) -> str:
        """Until when a stop holds: 停到你手动恢复 — or, with the minutes set: 停到它连续 10 分钟没再在 BTC 5 分钟吃单（那时自动恢复）或你手动恢复."""
        minutes = self.resume_ms() // 60_000
        return f"停到它连续 {minutes} 分钟没再在 BTC 5 分钟吃单（那时自动恢复）或你手动恢复" if minutes else "停到你手动恢复"

    def quiet(self, now: int) -> tuple[int, int] | None:
        """1.155.62 — while stopped: the span over which every watched address is known to have taken nothing in the card's rounds, (from,
        to) in ms; None while that is not known. From: the last take seen (the stop's ``last``) — or, later than that, where a list began
        to be read (a controller made anew reads WATCH_RESTART_BACK_MS back and no farther; an address added is watched from then) or
        the last match that could not be judged (``unsure``). To: where every list has been read — the start of its last answered
        poll, less what a poll reads back (overlap_ms: a match is listed seconds after it executed, and one not listed yet is not known
        of). A list not answered moves nothing on: the time it is dark is not quiet, and what was taken meanwhile is read when it answers
        again (read: from its last answered poll on). Not known at all while a list has not been read once, a poll left matches unread
        (``over``) or a new-protocol match still waits for its market (``owing``). With nobody watched any more (the addresses emptied
        while stopped): up to now."""
        hit = self.hit
        if hit is None:
            return None
        feeds = self.feeds(self.watched())
        if any(feed not in self.polled or self.over.get(feed) or self.owing.get(feed) for feed in feeds):
            return None
        start = max(int(hit.get("last") or hit.get("at") or 0), self.unsure, *(self.from_.get(feed, 0) for feed in feeds))
        return start, max(start, self.read_to(now))

    def read_to(self, now: int) -> int:
        """Up to when every list is read in full (quiet's ``to``, before it is held at the span's start): the start of its last answered
        poll, less what a poll reads back (overlap_ms); now with nobody watched. Called with every list answered once."""
        feeds = self.feeds(self.watched())
        return min(self.polled[feed] for feed in feeds) - self.overlap_ms() if feeds else now

    def auto_resume(self, now: int) -> bool:
        """1.155.62 — PREOPEN_BTC5_WATCH_RESUME_MINUTES: the stop lifted by itself once every watched address is known to have taken nothing in
        the card's rounds for that long (quiet); whether it was. As the owner's own resume lifts it, but for where the addresses' times
        go: not to now — to the second after the last take seen. Nothing taken since is known of, and a take of just before this moment
        that Predict lists just after it (seconds late, as every match is) is one to stop the card for again: nobody was told of it.
        Told to the owner; a notice no chat took is said again from turn (``lifted``)."""
        need = self.resume_ms()
        if self.hit is None or not need:
            return False
        span = self.quiet(now)
        if span is None or span[1] - span[0] < need:
            return False
        hit, self.hit = self.hit, None
        last = int(hit.get("last") or hit.get("at") or 0)
        for a in list(self.since):
            self.since[a] = max(self.since[a], last + 1000)
            self.floor[a] = max(self.floor.get(a, 0), last + 1000)
        self.lift_at = now  # (what is read of before this moment from now on undoes the lift: lift_undone)
        self.save()
        minutes, again = need // 60_000, int(hit.get("again") or 0)
        LOG.warning("开盘前预挂：盯的地址 %s 起没有再在 BTC 5 分钟吃单，满了 %d 分钟，BTC 5 分钟自动恢复", day_hms(last, now), minutes)
        text = (f"▶️ BTC 5 分钟“指定地址出现就停”自动恢复了：盯的地址最后一次在 BTC 5 分钟吃单是 {day_hms(last, now)}，之后连续 {minutes} 分钟没有再吃"
                f"（“它多少分钟没再吃单就自动恢复”设的是 {minutes} 分钟）。这次是 {day_hms(int(hit['at']), now)} 停的，停了 {span_words(max(0, now - int(hit['at'])) / 1000)}"
                + (f"，停着的时候又看到它吃单 {again} 笔" if again else "") + f"。{self.back_words()}")
        key = f"{WATCH_NOTE_KEY}:auto:{now}"
        self.tell_tried = time.monotonic()
        self.lifted = None if self.ctl.notify(text, key=key) else (text, key)
        if self.lifted is not None:
            self.save()  # (owed: kept, for the controller after this one too)
        return True

    def lift_undone(self, fresh: list[tuple[dict, int]], now: int) -> bool:
        """1.155.62 (the independent review, 01-02) — whether takes seen with nothing of the card's near (Controller.watch_armed) stop it all
        the same, for a stop lifted by itself a moment ago (lift_at): one that executed no later than the lift — taken in the very minutes
        the lift took for quiet, and listed by Predict after it — or, for WATCH_LIFT_ARM_MS from the lift, any: the rounds the stop kept off
        the book are on their way back. A stop that outlasted every round quoted when it began left no record for watch_armed to see
        coming back (the rounds listed meanwhile are found by the discovery's next pass): a take of six seconds before the lift, listed a
        second after it and read before that pass, was passed by for good, and the card quoted again at once. Where no round the take
        reaches is about to be quoted (Controller.watch_coming: the mode paused, the weekend, the card at its own loss line) it touches
        nothing, as ever."""
        at = self.lift_at
        if not at:
            return False
        if now - at > WATCH_LIFT_KEEP_MS:
            self.lift_at = 0  # (long ago: nothing of before it is read any more — written with the next save)
            return False
        if now - at > WATCH_LIFT_ARM_MS and not any(e["executed"] <= at for e, _ in fresh):
            return False
        return self.ctl.watch_coming(now, {start for _, start in fresh})

    def back_words(self) -> str:
        """What a stop lifted by itself brings back, as things are now, and what stops the card again — the notice's last sentences. 1.155.62
        (the independent review, 01-02): again_words' 重新挂 was said with the whole mode paused, and nothing was quoted; the same at the
        weekend, with no round to quote before Monday's, and with the card at its own loss line for the day."""
        ctl, key, then = self.ctl, core.PREOPEN_WATCH_CARD, "到那时它再在 BTC 5 分钟吃单，会再停"
        if why := ctl.withdrawing():
            return f"不过 BTC 5 分钟现在不挂：{why}。这一条解除以后才按设置重新挂；{then}"
        starts = ctl.watch_starts()
        if not starts:
            return f"不过 BTC 5 分钟眼下没有要挂的场次（周末不挂、指定时间段不挂这些照旧），到有场次要挂的时候按设置挂；{then}"
        if ctl.card_stopped(key, starts[0]):  # (today's rounds its own line's; tomorrow's, where this mode looks that far, are quoted)
            return f"不过 {ctl.card_stop_text(key)}；明天开场的场次按设置挂。它再在 BTC 5 分钟吃单，会再停"
        return f"{self.again_words()}。它再在 BTC 5 分钟吃单，会再停"

    def unsay(self) -> None:
        """A lift by itself not told yet that is no longer to be told: let go, and out of what is kept."""
        if self.lifted is not None:
            self.lifted = None
            self.save()

    def auto_words(self, now: int) -> str:
        """While stopped, what lifts the stop by itself, for /preopen and the control page: "" with the minutes 0; else 它连续 10 分钟没再在
        BTC 5 分钟吃单就自动恢复（最早约 23:31:38） — or why that is not known now (quiet); 已经安静够久 where the quiet known is that long
        already (the minutes set, or made fewer, while stopped: lifted at the loop's next step)."""
        need = self.resume_ms()
        if self.hit is None or not need:
            return ""
        text = f"它连续 {need // 60_000} 分钟没再在 BTC 5 分钟吃单就自动恢复"
        span = self.quiet(now)
        if self.dark(time.monotonic(), 10.0):
            return text + "（现在查不到它的成交记录：查得到以前不会自动恢复，查得到以后把这段时间补读完再接着算）"
        if span is None:
            return text + "（它的成交记录现在没读全，读全以前不会自动恢复）"
        # as late as the reading is behind the clock (overlap_ms, and a poll) — by where the lists are read to, not the span's end: in a
        # stop's first seconds that is held at the take itself, and the time said was as many seconds early (the demo of 1.155.62: 23:58:41
        # said five seconds after a take of 23:56:33, lifted 23:58:48)
        due = span[0] + need + max(0, now - self.read_to(now))
        return text + (f"（最早约 {day_hms(due, now)}）" if due > now else "（已经安静够久，马上恢复）")

    def own(self) -> str:
        """This account's own address (its own takes are the model trader's and the rule taker's: never watched)."""
        return str(getattr(getattr(getattr(self.ctl.owner, "live", None), "wallet", None), "maker", "") or "").lower()

    def watched(self) -> list[str]:
        return [a for a in getattr(self.settings(), "watch_addresses", ()) if a != self.own()]

    def card(self) -> Any:
        return next(r for r in core.preopen_cards() if r.key == core.PREOPEN_WATCH_CARD)

    def save(self) -> None:
        """The stop and the addresses' times kept with the ledger (a start finds them). One the file does not take now is owed there
        (Ledger.put) and written with the records' next."""
        self.dirty, self.saved_at = False, time.monotonic()
        try:
            self.ctl.ledger.put(WATCH_KEY, {"hit": self.hit, "since": dict(self.since), "lags": list(self.lags),
                                            **({"lift": self.lift_at} if self.lift_at else {}),  # (1.155.62: none while no stop was ever lifted by itself)
                                            **({"lifted": list(self.lifted)} if self.lifted else {})})
        except Exception as error:
            LOG.warning("开盘前预挂：“指定地址出现就停”的状态这次没写进数据库（%s），和下一批记录一起补写", core.clean_error(error) or type(error).__name__)

    def feeds(self, addresses: Iterable[str]) -> list[tuple]:
        """The lists asked for: each address's on Predict's own protocol and — while this mode reads that (v2_reads) — on the new one."""
        lists = ("v1", "v2") if self.ctl.v2_reads() else ("v1",)
        return [(a, which) for a in addresses for which in lists]

    def pace_every(self, feeds: int) -> float:
        """How often each feed is asked: WATCH_EVERY_S — or, where all of them together would take more than WATCH_SHARE of the pace their
        requests draw from (the key's order reads'; where those have none of their own, its orders' and cancels'), as much less often as
        keeps them within it. The independent review, 01-01: on a key paced at 220 a minute three addresses' polls (180) left the mode's
        backlog of placements nothing at all, and on one of 1,408 took an eighth of it. Where the order reads have a pace of their own
        (production: 1,600 a minute) three addresses are 198 — a second apart; on both protocols 396, every 1.65 seconds (WATCH_SHARE:
        240). Counted with the one poll in WATCH_DEEP_POLLS that asks twice (read_older)."""
        pace = float(self.ctl.watch_pace() or 0.0)
        asks = feeds * 60.0 * (1 + 1 / WATCH_DEEP_POLLS)  # what a minute of them a second apart asks
        if pace > 0 and asks / WATCH_EVERY_S > WATCH_SHARE * pace:
            return min(WATCH_EVERY_MAX_S, asks / (WATCH_SHARE * pace))
        return WATCH_EVERY_S

    def overlap_ms(self) -> int:
        """How far a poll reads back before the last one: WATCH_OVERLAP_MS — or three times the slowest a match was seen after it executed
        (``lags``) and two seconds, up to WATCH_OVERLAP_MAX_MS. The independent review, 01-01: fifteen seconds were a hard limit — a match
        listed sixteen late was never read, and with this machine's clock eight seconds ahead of Predict's one listed eight late. A clock
        ahead shows as a longer lag, and so reads back farther by itself; one so far ahead that nothing is ever seen is not told apart from
        an address that takes nothing (the whole bot goes by this clock: its cancel times too)."""
        slowest = max(self.lags, default=0)
        return int(min(WATCH_OVERLAP_MAX_MS, max(WATCH_OVERLAP_MS, 3 * slowest + 2_000)))

    # --- the loop -------------------------------------------------------------------------------------------------------------------
    def turn(self) -> None:
        """One step: the addresses as set now taken in (one new is watched from now, one gone forgotten; the switch off lifts a stop),
        and each list of theirs that is due asked for — a task each, so that one left unanswered keeps no other waiting."""
        now, mono = self.ctl.now(), time.monotonic()
        if not self.on():
            self.unsay()  # (1.155.62: a lift by itself not told yet — the switch is off, and said days later it would be news of nothing)
            if self.hit is not None or self.since or self.began:
                self.off(now)
            return
        if not self.quoted():
            self.unsay()  # (...the card no longer quoted: the same)
            return
        addresses = self.watched()
        changed = False
        for a in addresses:
            if a not in self.since:
                self.since[a] = self.floor[a] = now
                changed = True
        for a in [a for a in self.since if a not in addresses]:
            self.forget(a)
            changed = True
        feeds = self.feeds(addresses)
        for feed in [f for f in self.began if f not in feeds]:  # (a list no longer read: the new protocol's reads switched off)
            self.drop(feed)
        for feed in feeds:
            if feed not in self.began:
                self.began[feed] = mono
                self.from_[feed] = max(self.floor.get(feed[0], 0), now - WATCH_RESTART_BACK_MS)
        if changed or self.dirty and mono - self.saved_at >= WATCH_SAVE_S:
            self.save()
        if self.hit is not None and not self.hit.get("told") and mono - self.tell_tried >= WATCH_TELL_AGAIN_S:
            self.tell_stop(now)  # (no chat took the stop's notice: said again till one does)
            if self.dirty:
                self.save()      # (taken now: kept at once — a controller made anew meanwhile said it a second time)
        if self.lifted is not None and mono - self.tell_tried >= WATCH_TELL_AGAIN_S:  # 1.155.62 (auto_resume's notice: as the stop's own)
            self.tell_tried = mono
            if self.ctl.notify(self.lifted[0], key=self.lifted[1]):  # (stopped again meanwhile: trip let it go — that notice says where things are)
                self.unsay()
        self.auto_resume(now)
        if not feeds:
            return
        self.every = self.pace_every(len(feeds))
        cooling = self.ctl.watch_cooling()
        for feed in feeds:
            if feed in self.asking or mono < self.next_at.get(feed, 0.0):
                continue
            if cooling > 0:  # the mode's key cools down after a 429 of its own: nothing is asked into that, and at once when it is over
                self.errors[feed] = "这把 Key 在限流冷却中，冷却完接着查"
                continue
            self.next_at[feed] = mono + self.every
            self.asking[feed] = asyncio.create_task(self.ask(feed), name="preopen-watch-ask")
        self.tell_dark(mono)

    def dark(self, mono: float, least: float) -> list[tuple]:
        """The feeds not answered for ``least`` seconds or more: (feed, for how long) each."""
        out = []
        for feed, began in self.began.items():
            if self.errors.get(feed) and (gone := mono - (self.answered.get(feed) or began)) >= least:
                out.append((feed, gone))
        return out

    def feed_words(self, feeds: Iterable[tuple], whole: bool = True) -> str:
        """Whose matches, in words: Predict 的成交记录 for every list there is (``whole``); else each address's — 0x1234…abcd 的成交记录 —
        and, while both protocols are read, which list: 的新协议成交记录."""
        feeds = list(feeds)
        if whole and set(feeds) >= set(self.began):
            return "Predict 的成交记录"
        two = any(which == "v2" for _, which in self.began)
        return "、".join(f"{short_address(a)} 的{('新协议' if which == 'v2' else '老协议') if two else ''}成交记录" for a, which in feeds)

    def dark_words(self, dark: list[tuple]) -> str:
        """已经 1 分查不到 Predict 的成交记录（HTTP 500: …） — the longest of them, and why (two reasons at the most)."""
        whys = list(dict.fromkeys(self.errors.get(feed, "") for feed, _ in dark))
        return f"已经 {span_words(max(gone for _, gone in dark))}查不到 {self.feed_words([feed for feed, _ in dark])}（{'；'.join(whys[:2])}）"

    def tell_dark(self, mono: float) -> None:
        """The owner told of the feeds not answered for WATCH_FAIL_TELL_S — those not told of yet, by name where others are answered — and
        (tell_back) once they are answered again. Named with them: those not answered for nearly as long (WATCH_FAIL_NEAR_S less). Three
        addresses are asked for a fraction of a second apart, and are that far apart in this too: in the offline demonstration, 01-01,
        with every list refused the notice named the first address alone, as if the other two were answered."""
        due = [feed for feed, _ in self.dark(mono, WATCH_FAIL_TELL_S) if feed not in self.dark_told]
        new = [(feed, gone) for feed, gone in self.dark(mono, WATCH_FAIL_TELL_S - WATCH_FAIL_NEAR_S) if feed not in self.dark_told] if due else []
        if new and mono - self.fail_tried >= WATCH_FAIL_TELL_S:
            self.fail_tried = mono
            every = set(feed for feed, _ in new) >= set(self.began)
            tag = "+".join(sorted(f"{a[-6:]}{'' if which == 'v1' else 'n'}" for (a, which), _ in new))
            if self.ctl.notify(
                    f"⚠️ BTC 5 分钟“指定地址出现就停”开着，但{self.dark_words(new)}。查不到的时候照常挂单，"
                    + ("这段时间里地址出现了也不会停" if every else "这部分里的吃单这段时间看不到、也不会因此停")
                    + "；查得到以后自动接着盯。", key=f"{WATCH_NOTE_KEY}:dark:{tag}"):
                self.dark_told.update(feed for feed, _ in new)
        self.tell_back()

    def tell_back(self) -> None:
        """The feeds the owner was told are not answered, answered again: said once every one of them is."""
        if self.dark_told and not any(self.errors.get(feed) for feed in self.dark_told):
            back, self.dark_told = sorted(self.dark_told), set()
            self.ctl.notify(f"✅ {self.feed_words(back)}又查得到了，BTC 5 分钟“指定地址出现就停”接着盯。", key=f"{WATCH_NOTE_KEY}:back:{self.ctl.now()}")

    def forget(self, address: str) -> None:
        for held in (self.since, self.floor, self.newest, self.known, self.known_at):
            held.pop(address, None)
        self.unknown_told.discard(address)
        for feed in [f for f in self.began if f[0] == address]:
            self.drop(feed)

    def drop(self, feed: tuple) -> None:
        """A feed no longer asked for: what was held of it let go, its poll under way ended. 1.155.62 (the independent review, 01-02): a
        new-protocol match of it still waiting for its market (``owing``) is never judged now — nothing is known quiet up to it (quiet)."""
        for e, _ in (self.owing.get(feed) or {}).values():
            self.unsure = max(self.unsure, int(e["executed"]))
        for held in (self.began, self.from_, self.polled, self.deep_at, self.next_at, self.wait, self.answered, self.errors, self.over, self.owing,
                     self.lost):
            held.pop(feed, None)
        self.dark_told.discard(feed)
        self.over_told.discard(feed)
        if (task := self.asking.pop(feed, None)) is not None:
            task.cancel()

    def off(self, now: int) -> None:
        """The switch off: nobody is watched, and a stop in force is lifted with it."""
        hit, self.hit = self.hit, None
        self.lift_at, self.lifted = 0, None
        for a in list(self.since):
            self.forget(a)
        for feed in list(self.began):
            self.drop(feed)
        self.fault, self.lookup_error = "", ""
        self.save()
        if hit is not None:
            self.ctl.notify(f"▶️ BTC 5 分钟“指定地址出现就停”关掉了：{day_hms(int(hit['at']), now)} 起的停也一起解除"
                            + (f"，{self.again_words()}。" if self.quoted() else "。"), key=f"{WATCH_NOTE_KEY}:off:{now}")

    def again_words(self) -> str:
        """What a lifted stop brings back — and how soon: a record withdrawn is quoted again once its last read is in (a minute after the
        withdrawal: supersedable) and the discovery re-reads what it knows, which it does not while a card's next listing is due (sprinting:
        the new round's place in the queue comes first; in the offline demonstration, 01-01, a round lifted 300 s before its start waited
        that out and was then past the entry cut-off). An old rule, left as it is: the words say it."""
        cutoff = int(self.ctl.settings.timing(core.PREOPEN_WATCH_CARD).entry_cutoff)
        if self.every_round():  # (every order of the card: as many as a first fill of the book, placed at the pace of one)
            return (f"BTC 5 分钟按设置重新挂：撤掉的场次里，离开场还有 {cutoff} 秒以上的全部重新挂上（重新排队；最近的场次先挂，单多的时候全部挂完要几分钟到十几分钟，"
                    f"正赶上新场次发布的那一阵还要等它过去），等到不足 {cutoff} 秒的那一场不挂了")
        return f"BTC 5 分钟按设置重新挂：撤掉的场次里，离开场还有 {cutoff} 秒以上的重新挂上（重新排队；一般几秒到一分钟，正赶上新场次发布的那一阵要等它过去，最多两三分钟），等到不足 {cutoff} 秒的那一场不挂了"

    async def ask(self, feed: tuple) -> None:
        """One poll of a feed: what the address has taken on that list since its last one, and (Predict's own list: once, and again while
        there is none) whether Predict lists a match of it at all. Never raises: a poll that fails is tried again after a pause, and stops
        nothing. A fault in taking its answer in counts as a poll failed — nothing of it is marked as seen, the next one reads it again
        (the independent review, 01-01: such a fault left its matches seen and unjudged, with no word)."""
        address = feed[0]
        before, began = self.answered.get(feed, 0.0), self.ctl.now()
        try:
            events = await asyncio.wait_for(self.read(feed), WATCH_POLL_S)
            mine = self.asking.get(feed) is asyncio.current_task()  # (not one forgotten, or of a switch turned off, while it was out)
            if mine:
                self.errors.pop(feed, None)
                self.tell_back()  # (answered again: said before the stop this answer may bring)
                try:
                    # (how long after it executed a match is seen is measured from one poll to the next at the usual pace alone)
                    self.take(address, events, steady=bool(before) and time.monotonic() - before <= 2.5 * self.every)
                except Exception as error:
                    LOG.warning("开盘前预挂：指定地址出现就停：处理 %s 的成交时出错", short_address(address), exc_info=True)
                    raise core.RemoteError(f"处理它的成交时出错（{core.clean_error(error) or type(error).__name__}），下一轮重读") from error
        except asyncio.CancelledError:
            raise
        except Exception as error:
            text = str(error)
            self.errors[feed] = "超时没有应答" if isinstance(error, asyncio.TimeoutError) else core.clean_error(error) or type(error).__name__
            after = float(getattr(error, "retry_after", 0) or 0)
            if "限流冷却中" in text:  # this client's own cooldown after a refusal (PredictApi.call: nothing was sent): waited out, no new failure
                pause = max(after, 1.0)
            else:
                # Predict's own refusal of this poll (a 429) is asked again far less often: Predict has said the pace is too much. (It is the
                # watch's own — its clients note none against the key's pace, and share no cooldown: Controller.watch_api.)
                low, high = WATCH_REFUSED_S if text.startswith("HTTP 429") else WATCH_BACKOFF_S
                self.wait[feed] = min(high, max(low, self.wait.get(feed, 0.0) * 2))
                pause = max(self.wait[feed], after)
            self.next_at[feed] = time.monotonic() + pause
        else:
            self.polls += 1
            if mine:
                self.wait.pop(feed, None)
                self.answered[feed], self.polled[feed] = time.monotonic(), began
        finally:
            if self.asking.get(feed) is asyncio.current_task():
                del self.asking[feed]

    async def read(self, feed: tuple) -> list[dict]:
        """The matches the address took on this feed's list since its last answered poll began, less what is read back (overlap_ms) — the
        first time: since its fills count. Every one of that span (pages), not the newest alone. The bound is put a millisecond before its
        second: Predict dates a match by its second and leaves out what is not after the bound — one of that very second, taken after the
        address was first watched or the stop lifted, is asked for (and counted: take)."""
        address, which = feed
        api = self.ctl.watch_client(which)
        path, windows = ("/v2/orders/matches", self.own_windows()) if which == "v2" else ("/orders/matches", None)
        base = max(self.floor.get(address, 0), self.from_.get(feed, 0))
        after = max(base, self.polled[feed] - self.overlap_ms()) if feed in self.polled else base
        after = after - after % 1000 - 1
        events = await self.pages(api, path, feed, after, windows)
        events += await self.read_older(api, path, feed, base, after, windows)
        if which == "v2":
            events = await self.read_new(api, feed, events)
        if events:  # (one it took: Predict knows the address)
            self.known[address] = max(int(self.known.get(address) or 0), max(e["executed"] for e in events))
        elif which == "v1":
            gone = time.monotonic() - self.known_at.get(address, -1e9)
            if address not in self.known and gone >= WATCH_KNOWN_RETRY_S or self.known.get(address, 0) is None and gone >= WATCH_KNOWN_S:
                await self.look_up(address)
        return events

    async def read_older(self, api: Any, path: str, feed: tuple, base: int, after: int, windows: Mapping[str, str] | None) -> list[dict]:
        """One poll in WATCH_DEEP_POLLS of a feed: what its address took before the span that poll read (``after``), back to
        WATCH_OVERLAP_MAX_MS before the last answered one. A match Predict lists later than the span reads back — fifteen seconds, until a
        slower one has been seen — was never read; and none being seen, the span never grew: blind for good to an address whose matches
        are listed that late, with no word of it (found running the independent review's own script again, 01-01: listed seventeen
        seconds late — not seen). One seen so is the span's measure from then on (overlap_ms), and the polls of every second read that
        far themselves. Asked once in its turn, answered or not (a failure is the poll's: asked again with backoff, without this). Where
        WATCH_PAGES full pages were read and more were left, nothing is said: the span of every second is read whole by its own poll."""
        mono = time.monotonic()
        if feed not in self.polled or mono - self.deep_at.get(feed, -1e9) < WATCH_DEEP_POLLS * self.every - 0.05:
            return []
        self.deep_at[feed] = mono
        far = max(base, self.polled[feed] - WATCH_OVERLAP_MAX_MS)
        far = far - far % 1000 - 1
        if far >= after:
            return []
        return await self.pages(api, path, feed, far, windows, before=after + 1)

    async def read_new(self, api: Any, feed: tuple, events: list[dict]) -> list[dict]:
        """Predict's new protocol's list: a match there names its market by id alone. One whose market is not among this mode's records
        (own_windows) is looked up — WATCH_LOOKUPS markets a poll — and kept meanwhile (``owing``), whatever the span read back has moved to:
        for WATCH_OWING_S, then given up and said (the independent review, 01-01: a look-up that failed was no failure — the match left the
        span after fifteen seconds with no word)."""
        mono, owing = time.monotonic(), self.owing.setdefault(feed, {})
        ready = []
        for e in events:
            if e["window"] is not None:
                ready.append(e)
            elif e["key"] not in self.seen and e["key"] not in owing:
                if len(owing) < WATCH_OWING:
                    owing[e["key"]] = [e, mono]
                else:  # (1.155.62: not kept — more of them than are held: not judged, and nothing is known quiet up to it — quiet)
                    self.unsure = max(self.unsure, int(e["executed"]))
        looked: dict[str, str | None] = {}
        failed = ""
        for key, (e, since) in list(owing.items()):
            market = e["market"]
            if market in self.windows:
                window: str | None = self.windows[market]
            elif market in looked:
                window = looked[market]
            elif len(looked) < WATCH_LOOKUPS:
                try:
                    window = await self.window_of(api, market)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    window, failed = None, core.clean_error(error) or type(error).__name__
                looked[market] = window
            else:
                window = None
            if window is not None:
                e["window"], e["owed"] = window, True  # (owed: how late it is taken in is the look-up's doing, not the list's — take)
                ready.append(e)
                del owing[key]
            elif mono - since >= WATCH_OWING_S:
                del owing[key]
                self.seen[key] = e["executed"]  # (given up: not kept anew by the poll that reads it again)
                self.unsure = max(self.unsure, int(e["executed"]))  # (1.155.62: never judged — it may have been a take in the card's rounds: quiet)
                self.lost[feed] = (self.lost.get(feed, (0, 0.0))[0] + 1, mono)
        if looked:
            self.lookup_error = failed
        return ready

    async def pages(self, api: Any, path: str, feed: tuple, after: int, windows: Mapping[str, str] | None, before: int | None = None) -> list[dict]:
        """The taker matches of the feed's address executed after ``after`` (and, read_older's, before ``before``): every page of them
        (WATCH_PAGES at the most), in whatever order Predict lists them (its own list: the newest first; the new protocol's does not
        say). Not the newest page alone, nor up to the first one seen before — the independent review, 01-01: a match is listed seconds
        after it executed and not in order, and one listed late behind ten newer ones of the same address (a page then, all of them seen)
        was never read; after a stretch without answers thirty newer ones hid it. A poll that read WATCH_PAGES full pages left some
        unread: kept in ``over``, said on /preopen and told once."""
        address = feed[0]
        query = {"signerAddress": address, "isSignerMaker": "false", "executedAfter": int(after),
                 **({} if before is None else {"executedBefore": int(before)}), "first": WATCH_PAGE}
        out: list[dict] = []
        cursor, more = "", True
        for _ in range(WATCH_PAGES):
            data = await api.call("GET", f"{path}?{core.urllib.parse.urlencode({**query, **({'after': cursor} if cursor else {})})}", timeout=WATCH_TIMEOUT_S)
            page = data.get("data") if isinstance(data, dict) else None
            if not isinstance(page, list):
                raise core.RemoteError(f"Predict 的 {path} 没有返回列表")
            out += [e for e in (watch_event(row, address, windows) for row in page) if e is not None]
            cursor = str(data.get("cursor") or "")
            if len(page) < WATCH_PAGE or not cursor:
                more = False
                break
        if before is not None:  # (read_older's: what it leaves unread is not said — nor does it take back what the span's own poll said)
            if more:  # (1.155.62, the independent review, 01-02: ...nor read, then or later: nothing is known quiet up to that span's top — quiet)
                self.unsure = max(self.unsure, int(before))
            return out
        if more:
            self.over[feed] = len(out)
            self.unsure = max(self.unsure, self.ctl.now())  # (1.155.62: what it left unread is never read: nothing is known quiet up to here — quiet)
            if feed not in self.over_told and self.ctl.notify(
                    f"⚠️ BTC 5 分钟“指定地址出现就停”：{self.feed_words([feed], whole=False)}"
                    f"一次往回读超过 {WATCH_PAGE * WATCH_PAGES} 笔，没读完的那些里要是有它在 BTC 5 分钟的吃单，这一轮没有算。"
                    "它吃单太密，或者刚有一段时间没查到；接着每秒照查。", key=f"{WATCH_NOTE_KEY}:over:{address[-6:]}{feed[1]}"):
                self.over_told.add(feed)
        else:
            self.over.pop(feed, None)
            self.over_told.discard(feed)
        return out

    async def look_up(self, address: str) -> None:
        """Whether Predict lists any match of the address, as taker or maker, on either protocol's list this mode reads: its latest one's
        time, None for none — an address typed wrong, or a sign-in wallet's in the account's place, is one nothing will ever be seen of.
        Said on /preopen, and told once. A list that does not answer leaves it unsaid, and asked again (WATCH_KNOWN_RETRY_S)."""
        self.known_at[address] = time.monotonic()
        latest: int | None = None
        for which, path in (("v1", "/orders/matches"), ("v2", "/v2/orders/matches"))[:2 if self.ctl.v2_reads() else 1]:
            try:
                data = await self.ctl.watch_client(which).call(
                    "GET", f"{path}?{core.urllib.parse.urlencode({'signerAddress': address, 'first': 1})}", timeout=WATCH_TIMEOUT_S)
            except asyncio.CancelledError:
                raise
            except Exception:
                if which == "v1":
                    raise
                return  # (the new protocol's list unanswered: none said of the address yet)
            page = data.get("data") if isinstance(data, dict) else None
            if not isinstance(page, list):
                return
            at = next((at for at in (iso_ms(row.get("executedAt")) for row in page if isinstance(row, dict)) if at), None)
            latest = max(latest or 0, at) if at else latest
        self.known[address] = latest
        if latest is None and address not in self.unknown_told:
            self.unknown_told.add(address)
            self.ctl.notify(f"⚠️ BTC 5 分钟“指定地址出现就停”盯的 {address} 在 Predict 上查不到任何成交。多半是地址抄错了——要填它的 Predict 账户地址"
                            "（个人主页、成交记录里显示的那个），不是它登录用的钱包。它要是真的还没成交过，成交以后这里会自己认出来。",
                            key=f"{WATCH_NOTE_KEY}:unknown:{address}")

    def own_windows(self) -> Mapping[str, str]:
        """New protocol: the markets of the card's rounds this mode has records of (a match there names its market by id alone), read into
        ``windows`` once a minute; a market not among them is looked up (window_of)."""
        mono = time.monotonic()
        if mono - self.windows_at >= 60.0:
            self.windows_at = mono
            if len(self.windows) > WATCH_WINDOWS:
                self.windows.clear()
            rolling, now = self.card(), self.ctl.now()
            first = now - now % rolling.window_ms - 3 * rolling.window_ms
            for start in range(first, now + core.DAY_MS + rolling.window_ms, rolling.window_ms):
                slug = rolling.slug_of(start)
                for pair in self.ctl.ledger.window_rows(slug)[:1]:
                    if pair.get("market_id"):
                        self.windows[str(pair["market_id"])] = slug
        return self.windows

    async def window_of(self, api: Any, market_id: str) -> str:
        """New protocol: the category slug of a market none of this mode's records name (its details, read once; "" for one that has none).
        Raises when that read fails: read_new keeps the match and asks again."""
        data = await api.call("GET", f"/markets/{core.path_seg(market_id)}", timeout=WATCH_TIMEOUT_S)
        market = data.get("data", data) if isinstance(data, dict) else {}
        self.windows[market_id] = str((market if isinstance(market, dict) else {}).get("categorySlug") or "")
        return self.windows[market_id]

    def take(self, address: str, events: list[dict], steady: bool) -> None:
        """A poll's matches taken in, the oldest first: each once (``seen``), those of before the address's time passed by, those in a
        round of the card counted — the first of them stops the card (trip), the later ones are what the stop says it took since. What
        was judged is marked as seen at the end alone: a fault on the way leaves the poll to be read again (ask).

        By the second: Predict dates a match by its second, so one of the very second the address's time falls in counts — taken after
        the stop was lifted, or before it and not seen until after: either way one the owner had not been told of."""
        now, rolling = self.ctl.now(), self.card()
        floor = self.floor.get(address, 0)
        floor -= floor % 1000
        new = [e for e in sorted(events, key=operator.itemgetter("executed")) if e["window"] is not None and e["key"] not in self.seen]
        fresh = [(e, start) for e in new if e["executed"] >= floor and (start := rolling.start_of(e["window"])) is not None]
        tripped = False
        for e, _ in fresh:
            for digest, shares in e.get("makers") or ():  # (before the stop it may trip: check_watch goes by them — took_whole)
                # (by the match — its transaction and the taker's order —: one listed twice, the new protocol's list beside the old, is one)
                self.took.setdefault(digest, {})[str(e["key"]).removeprefix("v2|")] = float(shares or 0)
        if fresh:
            last = max(e["executed"] for e, _ in fresh)
            far = min(max(start for _, start in fresh), now + WATCH_FAR_MS)  # (no round is listed farther ahead: a slug dated so is no range to walk)
            if self.hit is not None:
                grew = far > self.far_ms()
                self.hit["again"] = int(self.hit.get("again") or 0) + len(fresh)
                self.hit["last"] = max(int(self.hit.get("last") or 0), last)
                self.hit["far"] = max(self.far_ms(), far)  # (a round farther off than any before: it goes too, at the loop's next turn)
                self.dirty = True
                if grew:
                    self.save()  # (at once: a controller made anew before the next write quoted those rounds again — the review, 01-01)
            elif self.ctl.watch_armed(now, {start for _, start in fresh}) or self.lift_undone(fresh, now):
                self.trip(address, fresh, now)
                tripped = True
            else:  # nothing of the card's near, nor in the rounds it took in: no stop for it — now or later
                self.spared = [self.spared[0] + len(fresh), max(self.spared[1], last)]
                # ...later: its time moved past this take and kept. A controller made anew (a setting saved) read the last five minutes
                # again, found the orders back and stopped the card for a take three minutes old that had been passed by (the review, 01-01)
                if last + 1000 > self.since.get(address, 0):
                    self.since[address] = self.floor[address] = last + 1000
                    self.save()
        for e in new:
            self.seen[e["key"]] = e["executed"]
            self.newest[address] = max(self.newest.get(address, 0), e["executed"])
            if steady and e["executed"] >= floor and not e.get("owed"):
                self.lags.append(self.lag_ms(e["executed"], now))
                self.dirty = True
        while len(self.seen) > WATCH_SEEN:
            del self.seen[next(iter(self.seen))]
        while len(self.took) > WATCH_SEEN:
            del self.took[next(iter(self.took))]
        if tripped and self.dirty:
            self.save()  # (how late the stop's own matches were seen: kept with it)

    def took_whole(self, pair: dict) -> bool:
        """Whether the watched addresses' own matches say they took one side of this pair whole. The stop comes seconds after such a take, and
        this account's reads (a snapshot of several thousand resting orders: a quarter of a minute a round) have mostly not shown the fill
        by then: the pair was withdrawn with the rest, the other side of the very fill that stopped the card with it (seen in the offline
        demonstration, 01-01) — where the notice says it stays. An order's hash as Predict names it (api_hash) or as signed; the shares of
        several matches of one order add up; nothing is added to what the record itself shows (the same fill, read later, is not two: a
        side part filled by others before and the rest by the address is not known whole here, and goes with the rest)."""
        if not self.took:
            return False
        shares = pair_quote(pair)[1]
        for order in (pair.get("orders") or {}).values():
            took = max((sum(self.took.get(str(order[k]).lower(), {}).values()) for k in ("hash", "api_hash") if order.get(k)), default=0.0)
            if shares > 0 and took >= shares - 1e-9:
                return True
        return False

    @staticmethod
    def lag_ms(executed: int, now: int) -> int:
        """How long after it executed a match is seen: from the middle of the second Predict dates it by (WATCH_STAMP_HALF_MS)."""
        return max(0, now - executed - WATCH_STAMP_HALF_MS)

    def trip(self, address: str, fresh: list[tuple[dict, int]], now: int) -> None:
        """The card stopped: kept, told, and the rounds near their start withdrawn at once (Controller.check_watch)."""
        first, start = fresh[0]
        shares = sum(float(e["shares"] or 0) for e, _ in fresh)
        self.hit = {"at": now, "address": address, "window": first["window"], "start": start, "executed": first["executed"], "tx": first["tx"],
                    "matches": len(fresh), "shares": shares, "again": 0, "last": max(e["executed"] for e, _ in fresh),
                    "far": min(max(s for _, s in fresh), now + WATCH_FAR_MS), "lag": self.lag_ms(first["executed"], now), "told": False}
        self.dirty = True
        self.lifted, self.lift_at = None, 0  # (1.155.62: a lift by itself not told yet — this stop's notice says where things are; the lift is history)
        LOG.warning("开盘前预挂：盯的地址 %s 在 BTC 5 分钟吃单（%s，成交后约 %.1f 秒看到），BTC 5 分钟%s", address, first["window"], self.hit["lag"] / 1000,
                    self.until_words().replace("你", ""))
        try:
            self.ctl.check_watch(now)  # (the withdrawal first: its requests are on their way before anything is written or said)
        except Exception:  # (a fault in beginning it undoes no stop: the cancellation loop begins it again at its next turn)
            LOG.warning("开盘前预挂：指定地址出现就停：停的那一下撤单没发起，撤单循环下一轮接着撤", exc_info=True)
        self.tell_stop(now)
        self.save()

    def tell_stop(self, now: int) -> None:
        """The stop told to the owner (hit["told"]: whether a chat took it — said again from turn till one does)."""
        hit, minutes = self.hit, self.near_ms() // 60_000
        if hit is None:
            return
        self.tell_tried = time.monotonic()
        told = self.ctl.notify(
            f"⛔ 盯的地址出现了：{hit['address']}\n{self.took_words(hit, now)}，成交后约 {int(hit.get('lag') or 0) / 1000:.1f} 秒看到。\n"
            f"BTC 5 分钟预挂已停，{self.until_words()}：{self.range_words()}现在撤掉、不再挂"
            + ("，临近开场的先撤（已经看到有一边全部成交的档，另一边留着）。" if self.every_round() else
               f"（已经看到有一边全部成交的档，另一边留着）；更远的场次留着排队位置，进到 {minutes} 分钟以内再撤。")
            + f"别的卡不受影响。\n{'手动' if self.resume_ms() else ''}恢复：{WATCH_RESUME}。", key=f"{WATCH_NOTE_KEY}:stop:{hit['at']}")
        if told and not hit.get("told"):
            hit["told"] = True
            self.dirty = True

    def range_words(self) -> str:
        """Which rounds the stop holds: 全部场次 (every_round) — else 开场前 10 分钟以内的场次 and, its round farther off than that,
        和到它吃单的那一场（23:35 开场）为止的场次."""
        if self.every_round():
            return "全部场次"
        now, minutes, far = self.ctl.now(), self.near_ms() // 60_000, self.far_ms()
        text = f"开场前 {minutes} 分钟以内的场次"
        if far - now > self.near_ms():
            text += f"、和到它吃单的那一场（{dt.datetime.fromtimestamp(far / 1000, core.BEIJING).strftime('%H:%M')} 开场）为止的场次"
        return text

    def held_words(self) -> str:
        """What the stop keeps off the book, as /preopen and the control page say it: 全部场次不挂 — or 开场前 10 分钟以内的场次不挂，更远的留着、
        进到 10 分钟以内再撤."""
        if self.every_round():
            return f"{self.range_words()}不挂"
        return f"{self.range_words()}不挂，更远的留着、进到 {self.near_ms() // 60_000} 分钟以内再撤"

    def took_words(self, hit: dict, now: int) -> str:
        """12:03:05 在 BTC 5 分钟 12:05 开场的那一场吃单 2 笔、共 150 份."""
        start = dt.datetime.fromtimestamp(int(hit.get("start") or 0) / 1000, core.BEIJING).strftime("%H:%M")
        n = int(hit.get("matches") or 1)
        return (f"{day_hms(int(hit.get('executed') or hit['at']), now)} 在 BTC 5 分钟 {start} 开场的那一场吃单"
                + (f" {n} 笔、共" if n > 1 else "") + f" {float(hit.get('shares') or 0):,.12g} 份")

    def since_words(self, hit: dict, now: int) -> str:
        """What the address took since the stop, as far as it was seen (a poll reads WATCH_PAGE × WATCH_PAGES matches at the most)."""
        again = int(hit.get("again") or 0)
        return f"之后又看到它在 BTC 5 分钟吃单 {again} 笔，最近一笔 {day_hms(int(hit.get('last') or 0), now)}" if again else "之后没有再看到它在 BTC 5 分钟吃单"

    def resume(self) -> str:
        """The stop lifted by the owner: the reply's words, "" when the card was not stopped. What an address took up to now stops
        nothing any more; what it takes from now on does — from this second on (take), and past the second of the last one seen of it."""
        if self.hit is None:
            return ""
        now = self.ctl.now()
        hit, self.hit = self.hit, None
        for a in list(self.since):
            self.since[a] = self.floor[a] = max(now, self.newest.get(a, 0) + 1000, int(hit.get("last") or 0) + 1000)
        self.next_at.clear()
        self.save()
        return (f"▶️ BTC 5 分钟“指定地址出现就停”已恢复（{day_hms(int(hit['at']), now)} 停的，停了 {span_words(max(0, now - int(hit['at'])) / 1000)}；"
                f"{self.since_words(hit, now)}）。{self.again_words()}。盯的地址从现在起再吃单，会再停")

    # --- what is said ---------------------------------------------------------------------------------------------------------------
    def stop_words(self) -> str:
        """Why a round near its start is not quoted (before_send, a withdrawal's reason), "" while the card is not stopped."""
        if not self.holding():
            return ""
        minutes = self.resume_ms() // 60_000  # (1.155.62)
        return (f"盯的地址 {short_address(str(self.hit.get('address') or ''))} {hms(int(self.hit['at']))} 出现，BTC 5 分钟停到"
                + (f"它 {minutes} 分钟没再吃单或手动恢复" if minutes else "手动恢复"))

    def mark(self) -> tuple:
        """What tells whether the stop was tripped or lifted since (Controller.stops_mark: the control page's copy goes by it)."""
        return (self.on(), int(self.hit["at"]) if self.hit is not None else 0)

    def state(self) -> dict:
        """For the control page (LiveBot.preopen_page): {} while off or the card not quoted; else whether the card is stopped (since when,
        by which address, what it took) and what is wrong with the watching itself."""
        if not self.on() or not self.quoted():
            return {}
        now = self.ctl.now()
        out: dict = {"on": True, "minutes": self.near_ms() // 60_000, "addresses": len(self.watched())}
        if self.hit is not None:
            out["stopped"] = {"at": int(self.hit["at"]), "address": str(self.hit.get("address") or ""), "words": self.took_words(self.hit, now),
                              "since": self.since_words(self.hit, now), "range": self.range_words(), "held": self.held_words()}
            if auto := self.auto_words(now):  # (1.155.62: what lifts it by itself — left out while the owner alone does)
                out["stopped"]["auto"] = auto
        if why := self.trouble():
            out["trouble"] = why
        return out

    def trouble(self, listed: bool = False) -> str:
        """What keeps it from watching now, "" for nothing: no address set, one that is this account's own, one Predict lists no match
        of (left out where the addresses are ``listed`` with that said beside each: /preopen's line said it twice), a list not answered
        (whose, where the others are), more matches than a poll reads, a new-protocol match whose market is not known, matches seen so
        late that what is read back is near its limit, a fault of the loop itself."""
        set_ = tuple(getattr(self.settings(), "watch_addresses", ()))
        mono, said = time.monotonic(), []
        if not set_:
            said.append("还没填要盯的地址，现在谁也没盯")
        if self.own() and self.own() in set_:
            said.append(f"{short_address(self.own())} 是这个账户自己的地址，不盯")
        if not listed and (none := [a for a in self.watched() if a in self.known and self.known[a] is None]):
            said.append("、".join(short_address(a) for a in none) + " 在 Predict 上查不到任何成交，多半是抄错了")
        if dark := self.dark(mono, 10.0):
            said.append(f"{self.dark_words(dark)}，这段时间照常挂")
        if over := [feed for feed in self.began if self.over.get(feed)]:
            said.append(f"{self.feed_words(over, whole=False)}一次往回读超过 {WATCH_PAGE * WATCH_PAGES} 笔，没读完的那些里要是有 BTC 5 分钟的吃单就没算")
        owing = [since for held in self.owing.values() for _, since in held.values()]
        if owing and mono - min(owing) >= 10.0:
            said.append(f"新协议有 {len(owing)} 笔成交还查不到是哪个市场的（{self.lookup_error or '还没轮到查'}），查到以前不算")
        if lost := sum(n for n, at in self.lost.values() if mono - at <= WATCH_LOST_SAID_S):
            said.append(f"新协议有 {lost} 笔成交一直查不到是哪个市场的，没有算进去")
        if self.lags and 2 * max(self.lags) > WATCH_OVERLAP_MAX_MS:  # (read back less than twice the slowest seen)
            said.append(f"它的成交最慢约 {max(self.lags) / 1000:.0f} 秒才查得到，每次最多往回读 {WATCH_OVERLAP_MAX_MS // 1000} 秒，比这再慢的会漏")
        if self.fault:
            said.append(f"盯的这一步自己出错了（{self.fault}），下一步接着来")
        return "；".join(said)

    def line(self) -> str:
        """/preopen's line of it: "" while off or the card not quoted; else whom it watches, how often, how late a match is seen, whether
        the card is stopped and since when."""
        if not self.on():
            return ""
        if not self.quoted():  # (switched on for a card this mode does not quote: said, so that it is not taken for watching)
            return "BTC 5 分钟指定地址出现就停：开着，但 BTC 5 分钟不在现在挂的卡里，没有在盯\n"
        now, minutes, watched = self.ctl.now(), self.near_ms() // 60_000, self.watched()
        text = "BTC 5 分钟指定地址出现就停：开着"
        if watched:
            def one(a: str) -> str:
                if a not in self.known:
                    return a + "（还没查到结果）"
                if self.known[a] is None:
                    return a + "（⚠️ Predict 上查不到它的任何成交，核对有没有抄错）"
                return a + f"（它最近一笔成交 {day_hms(max(int(self.known[a] or 0), self.newest.get(a, 0)), now)}）"
            text += f"，盯 {len(watched)} 个地址：" + "、".join(one(a) for a in watched)
            if self.every <= 1.05 * WATCH_EVERY_S:
                text += "；每个每秒查一次它吃的单"
            else:  # (pace_every: asked less often than a second apart)
                text += (f"；每个每 {self.every:.1f} 秒查一次它吃的单（这把 Key 读订单的节拍每分钟 {float(self.ctl.watch_pace() or 0):,.0f} 次，"
                         f"查询最多占 {WATCH_SHARE:.0%}，所以比每秒一次慢）")
            if any(which == "v2" for _, which in self.began):
                text += "（老协议、新协议两份成交记录都查）"
            if self.lags:
                lags = sorted(self.lags)
                text += f"，它成交后中位约 {lags[len(lags) // 2] / 1000:.1f} 秒、最慢约 {lags[-1] / 1000:.1f} 秒被看到（最近 {len(lags)} 笔）"
        if why := self.trouble(listed=bool(watched)):
            text += f"；⚠️ {why}"
        if self.hit is not None:
            text += (f"\n⛔ BTC 5 分钟现在停着：{self.hit.get('address')} {self.took_words(self.hit, now)}（{day_hms(int(self.hit['at']), now)} 看到，"
                     f"已停 {span_words(max(0, now - int(self.hit['at'])) / 1000)}）；{self.held_words()}；"
                     f"{self.since_words(self.hit, now)}。" + (f"{auto}；手动恢复：" if (auto := self.auto_words(now)) else "恢复：") + WATCH_RESUME)
        elif watched:
            text += f"；出现后{self.until_words().replace('你', '')}，" + ("BTC 5 分钟的单全部撤掉" if self.every_round() else f"撤开场前 {minutes} 分钟以内的场次")
            if self.spared[0]:
                text += (f"；{'BTC 5 分钟没有你的单挂着' if self.every_round() else '临近的场次里没有你的单'}的时候（周末不挂、暂停、止损停着）它吃单 {self.spared[0]} 笔，没有因此停"
                         f"（最近一笔 {day_hms(self.spared[1], now)}）")
        return text + "\n"


class Controller:
    """Discovery and cancellation run independently; a placement backlog cannot delay cancels."""
    def __init__(self, owner: Any):
        import live
        self.owner = owner
        self.settings = Settings.from_config(owner.config)
        # 1.155.49: read beside the loop while the process started (LiveBot.preopen_open); 1.155.55: ...or handed over by the last controller (preopen_hand_over)
        opened = getattr(owner, "preopen_opened", None)
        if isinstance(opened, Ledger):
            owner.preopen_opened = None
            if opened.path != self.settings.db:
                opened.close()
                opened = None
        self.ledger = opened if isinstance(opened, Ledger) else Ledger(self.settings.db)
        if left := getattr(owner, "preopen_unsaved", None):
            self.ledger.inherit(left)  # 1.155.46 (P1-001): what the last controller's file did not take, before anything is read off the records
        self.recon = Reconcile(self)  # 1.155.21: 对账 — the account's fills on Predict against the records, every hour (reconcile_loop)
        self.errors: collections.deque = collections.deque(maxlen=ERRORS_KEPT)  # (ms, text): the last problems (the error setter)
        self._error, self.error_ms = "", 0
        self.error = ""
        self.stop_words = ""  # 1.155.50: the operator's stop that refused an order at its gate, as the order's record says it (before_send)
        self.unwritten_ms, self.unwritten_why = 0, ""  # 1.155.43: since when the ledger cannot be written (0: it can), and what it says (wrote)
        self.write_wait_ms, self.write_again_ms = WRITE_RETRY_MS, 0  # ...how long after the last try the next is, and when (write_again)
        self.alive = True
        self.limited_at: collections.deque = collections.deque(maxlen=50)  # when a cooldown began (a 429 on the shared client)
        self.in_cooldown = False
        self.stuck_checked_ms = 0
        self.stop = asyncio.Event()  # this mode's own stop (the page switching it off, a settings change): its run() withdraws the orders on the way out
        self.manual_pause = self.ledger.pause()
        kept_loss = self.ledger.kept(LOSS_STOP_KEY)  # 1.155.12: this mode's own loss line tripped today and not lifted (loss_today): a restart keeps it
        self.loss_rec: dict = dict(kept_loss) if isinstance(kept_loss, dict) else {}
        kept_cards = self.ledger.kept(CARD_STOP_KEY)  # 1.155.24: the cards their own loss line stopped today (check_card_stops): a restart keeps them
        self.card_stops: dict[str, dict] = {str(k): dict(v) for k, v in kept_cards.items() if isinstance(v, dict)} if isinstance(kept_cards, dict) else {}
        self.card_stop_until: dict[str, int] = {}  # card key -> the end (ms) of the Beijing day its line tripped on: its windows starting before it are stopped (card_stopped)
        self.card_half: dict[str, tuple[int, dict, int]] = {}  # 1.155.54: ...and of a card that goes on with half its size instead -> (that end, what its rounds keep: half_ladder, since when)
        self.half_windows: dict[str, dict] = {}  # ...what the rounds resting as placed under another ladder keep of it (half_window), worked out once
        self.halved_rounds: dict[str, int] = {}  # ...those of them that have been halved, or were quoted on half -> since when their card was (to_halve): not again
        self.small = False  # ...whether a pair quoted at half its shares may rest: due looks for the ones to be whole again (half_over)
        self.next_cancel_ms: float = float("inf")  # 1.155.41: the soonest cancel time still ahead among the resting pairs (due notes it; the cancellation loop wakes for it: cancel_nap)
        self.windows_kept: dict = {}  # 1.155.41: window_starts' verdicts, kept across the discovery passes (its ``kept``)
        self.mark_card_stops()
        self.archived_ms = self.ledger.archived_at  # when the old finished records were last moved to the archive (archive: now, then every ARCHIVE_EVERY_MS)
        if not self.archived_ms:  # (1.155.49: else moved as a start read the file, beside the event loop: opened_ledger)
            self.archive(self.now())
        self.purged_ms = self.now()  # 1.155.10: ...and the archive's oldest deleted, their counts kept (purge: the cancellation loop's, every PURGE_EVERY_MS — not at a start)
        self.account_at = 0
        self.balance = 0.0
        self.balance_wall = 0.0  # 1.155.18 (P2-10): when the latest snapshot's balance read began (time.time(), ms) — usable_balance
        self.spent_log: collections.deque = collections.deque(maxlen=20_000)  # (wall ms, USDT) of each fill as it is learned (spent_since)
        self.refusals: collections.deque = collections.deque(maxlen=REFUSALS_KEPT)  # 1.154.81: refusal_context of each refusal seen since the start
        # 1.154.82 (an outside audit, 11-28): refusal_line's table since the start — the levels placed, by whether their market's bids were
        # past the balance as they went out (note_placed), and the refusals of those levels the same way; a refusal Predict says was a
        # post-only crossing, and one of a level placed before the start, apart (note_refused). Counters only, never saved
        self.refusal_table = {"placed_over": 0, "placed_under": 0, "refused_over": 0, "refused_under": 0, "crossing": 0, "before": 0}
        self.room_held: dict[str, tuple[int, str, str]] = {}  # 1.154.83: the levels held back for the balance — slug -> (when, why, its name)
        self.open_reserved = 0.0
        self.listed_ids: set[str] = set()
        self.unmanaged = 0  # open orders on the account that neither strategy placed: shown; their money is in the balance check (no hold since 1.126.0)
        self.unmanaged_detail: list[str] = []  # ...the first few described (/preopen check)
        self.placing: set[str] = set()
        self.cancelling: set[str] = set()
        self.queue: asyncio.PriorityQueue = asyncio.PriorityQueue()  # (start_ms, slug, candidate): the soonest window first
        self.queued: set[str] = set()
        self.skipped: dict[str, str] = {}  # slug -> why a listed window was not placed (the status line)
        # 1.155.51: what the owner was told is the ledger's (kept_times): each saved setting and each start makes a new controller, and it said it all again
        kept_stuck, kept_off = self.kept_times(STUCK_KEY), self.kept_times(TAKEN_OFF_KEY)
        self.stuck_told: set[str] = set(kept_stuck)  # the records the last notice of check_stuck was for, and when
        self.stuck_said_ms = max(kept_stuck.values(), default=0)
        # the orders others withdrew (note_taken_off): when the first and the last not told of yet were found (0: none), when the last notice
        # went out, and up to when what left the list needs no telling any more; the last day's themselves: order id -> (when, its record)
        self.taken_off = {"since_ms": 0, "last_ms": 0, "said_ms": kept_off.get("said_ms", -TAKEN_OFF_AGAIN_MS), "upto_ms": kept_off.get("upto_ms", 0)}
        self.taken: dict[str, tuple[int, dict]] = {}
        self.taken_again()
        self.left_list: dict[str, int] = {}  # the ids that were on the account's list and are not any more -> when (LEFT_LIST_MS)
        if getattr(last := getattr(owner, "preopen_handed", None), "keep_on_stop", False):  # (the one a saved setting ended, its orders left resting: it saw them there)
            self.left_list = {**last.left_list, **dict.fromkeys(last.listed_ids, self.off_since(self.now()))}
        self.skipped_at: dict[str, int] = {}  # slug -> when it was last judged so (asked again SKIP_RETRY_MS on)
        # 1.155.47 (the read-only audit, P2-032): the windows whose reads failed and have not been answered since (read_failed) — how many of
        # those failures were the window's own, since when, when it is asked again; the discovery's reads answered so far, and those that
        # failed since the last of them (silent); when a pass goes past what failed all the same (goes_past); the reads of such windows
        # under way beside the passes (read_apart), and what begins them while a pass lasts (apart_turns); the passes so far
        self.read_faults: dict[str, dict] = {}
        self.reads_answered = self.reads_unanswered = 0
        self.read_doubt_ms = 0
        self.fault_why = ""  # ...and why the last of them did (said once while nobody is answered, not for every window tried)
        self.reads_apart: dict[str, asyncio.Task] = {}
        self.apart_task: asyncio.Task | None = None
        self.scan_no, self.scanning = 0, False
        self.scan_note = ""  # what the last discovery pass did (the status line): windows read, levels found, what waits, what stopped it
        self.scan_note_ms = 0  # ...and when (1.155.51: the status puts the day before a note of another one)
        self.scan_state: dict = {"reads": 0, "asked": 0, "found": 0, "deferred": 0, "pending": 0, "stopped": "", "probed": 0}  # ...its counts
        self.rescan_ms = 0  # when the known-listed windows were last re-read (reread_known: at the poll's pace, between listings)
        self.scanned_ms = 0  # 1.155.43: when a listing's probe was last answered, or a pass had none to ask (LiveBot.stall_watch: a scan that gets no answer)
        self.listing_deltas: collections.deque = collections.deque(maxlen=20)  # ms: each new listing's time against the expected moment (the last listing a cycle on)
        self.category_full: bool | None = None  # whether the category answers carried everything an order needs (no details read) — None until a listing was read
        self.awaiting: dict[str, int] = {}  # card -> when its next window (beyond the known listing, not listed yet) entered the range: the sprint runs from then (1.133.1)
        self.listing_lags: collections.deque = collections.deque(maxlen=LISTING_LAGS)  # ms from a window's entry into the range to its listing seen (sprint_lead_ms)
        self.listing_miss: dict[str, int] = {}  # 1.154.90: window -> when the last probe that found it not listed yet went out (miss_ms), the latest last
        self.queue_looks: dict[str, asyncio.Task] = {}  # 1.154.90: window -> its book read right after its fresh placement (look_queue)
        self.queue_wait: dict[str, set[str]] = {}  # 1.154.92: window -> its fresh records resting whose book read is still to come
        # 1.154.93: the markets read by id before the category answers (sniff_round) — id -> when read, its createdAt, status, title,
        # its book as then (sniff_book); the highest id known (the records', the listings', those read so); the reads' counts
        self.sniffed: dict[str, dict] = {}
        self.id_top = 0
        self.sniff_stats: dict = {"reads": 0, "found": 0, "rounds": 0, "error": "", "error_at": 0}
        self.sniff_rest_until = 0.0
        self.sniff_tasks: set[asyncio.Task] = set()
        self.open_looks: dict[str, asyncio.Task] = {}  # 1.154.91: ...and as its matching is first seen on (look_open)
        self.account_pages = 1  # pages the last open-order snapshot took: its pace and staleness follow (ACCOUNT_PAGE_S)
        self.account_pages_v2 = 0  # ...those of Predict's new protocol among them (GET /v2/orders: always read on the mode's own key)
        self.account_page_rows = 0  # the rows Predict put on a full page of it (1.154.7): what LIVE_ORDERS_PAGE really got; 0 = no full page seen yet
        self.pages_near = 0  # 1.155.50: the pages one read takes, while the open orders fill PAGES_NEAR of them and more; 0 = room enough
        self.account_started_ms = 0  # when the snapshot read under way began (1.154.8: the hold says how far the first has come)
        self.snapshots_done = 0  # snapshots read whole since the start (1.154.8: first_snapshot_pending)
        self.started_ms = self.now()  # the controller's start (FIRST_SNAPSHOT_GRACE_MS)
        self.account_rows: list[dict] = []  # the last complete snapshot's rows: the owner's whole-account view when its own read is cut (LiveBot.live_full_list, 1.136.2)
        self.account_v2 = False  # 1.155.46: ...and whether the new protocol's orders are among them (v2_reads, as it was read)
        self.account_read_s = 0.0  # how long the last complete snapshot read took: the staleness allows for it (1.136.1)
        self.account_failed = ""  # why the last snapshot read failed, until one succeeds (the hold names it: 1.136.1)
        self.probe_turn = 0  # which card of a group whose next windows start together is the pass's sentinel (the rest read once it is seen listed)
        self.rate_samples: collections.deque = collections.deque(maxlen=130)  # (ms, requests so far): the request rate of the last minute (the status)
        self.parked: dict[str, tuple[int, dict]] = {}  # slug -> (retry_ms, candidate): held by hold() or the budget, placed again HOLD_RETRY_MS on, still queued
        self.full_scan_ms = 0  # discover: when the last full scan ran (FULL_SCAN_MS)
        self.keep_on_stop = False  # the owner's stop for a settings change: the orders stay on the book, the next controller takes them over
        self.relevelled = 0  # 1.154.95: resting deeper levels moved to their new place in the ladder at this start (relevel)
        self.resumed = self.requoted = 0  # the levels taken over at this start; those quoted again (superseded records) since
        self.resumed_windows: set[str] = set()  # 1.155.50: ...of which rounds
        self.requoted_windows: set[str] = set()  # ...and which rounds those were
        # 1.155.4 (PREOPEN_KEEP_PLACED): the pairs taken over that differ from the settings in what is signed into their orders — record
        # key -> (how: differs' "ladder" / "expiry", or "side": kept_how; the record's creation); and the windows holding one of another
        # price, size or level than the ladder's now -> those records' keys (frozen_window: nothing is added to them)
        self.kept: dict[str, tuple[str, int]] = {}
        self.frozen: dict[str, set[str]] = {}
        self.placed_at: collections.deque = collections.deque(maxlen=SPEED_KEPT)  # (ms, window) of each order Predict accepted (place_pair): the status's 速度 (1.154.57)
        self.fastest = (0, 0)  # ...and the most of them in any one minute since the start, with when (note_speed)
        self.taken_kept_ms = 0  # 1.154.97: when the most orders taken in a minute was last written to the ledger (note_speed)
        with contextlib.suppress(Exception):  # ...and the one kept by a start before, for this key (core.preopen_writes_uncapped)
            taken = self.ledger.kept("writes_taken")
            mine = str(getattr(owner.config, "preopen_api_key", "") or "")
            if isinstance(taken, dict) and mine and taken.get("key") == key_digest(mine):
                core.note_writes_taken(mine, int(taken.get("count") or 0), int(taken.get("at") or 0))
        self.speed_task: asyncio.Task | None = None  # /preopen 测速 under way (speed_run, 1.154.58)
        self.speed_state: dict = {}  # ...what it has done so far: its steps' outcomes, what it does now (speed_progress)
        self.speed_api: Any = None  # ...and the client its reads go out on (speed_client: made at the first test; the tests put their own in)
        self.speed_told: Any = None  # ...and the task that hands its report to whoever asked (LiveBot.cmd_preopen)
        self.released_at: collections.deque = collections.deque(maxlen=4096)  # when a withdrawn pair was released (accounted, nothing filled: bookkeep) — the status's pace of the final reads (1.154.54)
        self.rereading = False  # a known window's re-read is out (reread_known): the late final reads wait for it (behind_placements, 1.154.54)
        self.card_holds: dict[str, str] = {}  # card key -> why its windows are not quoted now (card_hold: near the day's limit, halted)
        self.card_checked_ms = 0
        self.listed_by_card: dict[str, int] = {}  # card key -> the latest window of it seen listed (the status, per card: a card never found stands out)
        for p in self.ledger.rows.values():
            key, start = str(p.get("key") or ""), int(p.get("start_ms") or 0)
            if start > self.listed_by_card.get(key, -1):
                self.listed_by_card[key] = start
        self.listed_until_ms = max(self.listed_by_card.values(), default=0)  # the latest window seen listed
        self.listed_at: dict[str, int] = {}  # card key -> when its latest window was first seen listed: the next listing is expected LISTING_CYCLE_MS on (poll_wait)
        self.allowance_cache: dict[str, tuple[int, int]] = {}  # exchange key -> (read at, allowance in wei)
        self.allowance_reads: dict[str, asyncio.Future] = {}  # ...and the read of it under way (allowance_read: one for every placement waiting)
        self.allowance_tasks: set[asyncio.Task] = set()  # 1.155.32: the reads begun beside a placement (allowance_refresh), ended with the mode
        self.allowance_notes: dict[str, str] = {}  # ...and, by exchange key, why the last of them failed — for /preopen, until it is read again
        self.details: dict[str, tuple[int, dict]] = {}  # market id -> (read at, its details): one read for every level of a window (1.154.2)
        self.detail_reads: dict[str, asyncio.Future] = {}  # market id -> the read of its details under way: the levels asking meanwhile share it (details_read, 1.154.60)
        self.account_lock = asyncio.Lock()
        # 1.154.0: PREOPEN_API_KEY — a second key of the account's for this mode alone: Predict limits each key (240 a minute by
        # default), so the mode's own traffic (thousands of orders, the snapshot's pages) has its own budget (its own PredictPacer)
        # and its own cooldown; without one, the bot's key and the bot's own client's cooldown, as before
        own_key = str(getattr(owner.config, "preopen_api_key", "") or "")
        key = own_key or owner.config.predict_api_key
        shared = None if own_key else getattr(owner.live, "api", None)  # the bot's own client: one rate-limit cooldown for all on the key
        self.api = safe_api(live.API_BASES[owner.config.live_chain], key, owner.live.wallet, self.before_send, shared)
        self.api.patient = True  # 1.154.1: its placements (hours ahead) wait for the key's pace like a read; its cancels (cancel_api, bulk_api) do not
        shared = shared or self.api  # (its own key: its three clients share one cooldown among themselves)
        # A separate request gate leaves cancellation capacity available even when
        # placement requests are queued or their HTTP responses are slow.
        self.cancel_api = safe_api(live.API_BASES[owner.config.live_chain], key, owner.live.wallet, None, shared)
        # 1.155.41: ...CANCEL_PARALLEL of its requests in flight: a cancel time's batches go side by side (remove_pairs) — with
        # five (PredictApi.PARALLEL) the sixth would stand a round trip behind the first. 1.155.44: CANCEL_SLOTS — eight requests
        # Predict left unanswered (single orders' removals, reads) held every slot for their whole timeout, a cancel time's behind them
        self.cancel_api.gate = asyncio.Semaphore(CANCEL_SLOTS)
        # 1.141.1: the batch withdrawals have a client of their own: a window's cancel at its cancel time and the final reads keep
        # the cancel client's slots (four batches of hundreds held them for seconds)
        self.bulk_api = safe_api(live.API_BASES[owner.config.live_chain], key, owner.live.wallet, None, shared)
        self.cancel_made = self.cancel_api  # the batches go through bulk_api while the cancel client is this one (the tests put their own in)
        # 1.154.11: the account snapshot on a client of its own, its page reads ahead of the mode's other reads on the key (those, and the
        # placements made hours ahead, leave the pacer's reserve: PredictApi.low) — 11-17 17:24: 242 pages (24,000 open orders) took 481 s
        # a read, a page every two seconds behind the placements and re-reads, and the snapshot went stale (账户快照过期，不再发送: every
        # placement held). snapshot_client(): this one, unless the tests put their own client in as the api
        self.snap_api = safe_api(live.API_BASES[owner.config.live_chain], key, owner.live.wallet, None, shared)
        self.api_made = self.api
        self.api.low = True
        # 1.154.21: a fresh listing's probe and its orders on a client of their own, ahead of the mode's low traffic on the key (the
        # re-reads, the backlog's placements) and beside the snapshot's pages — the first seconds after a listing are the queue
        # position; first(): this one, unless the tests put their own client in as the api
        self.first_api = safe_api(live.API_BASES[owner.config.live_chain], key, owner.live.wallet, self.before_send, shared)
        self.first_api.patient = True
        self.first_api.gate = asyncio.Semaphore(FIRST_PARALLEL)  # (1.154.59: the key's whole bucket of orders at a listing, side by side)
        # 1.155.60: 指定地址出现就停 (Watch) asks for its addresses' fills on a client of its own on the mode's key — its slots and its cooldown its
        # own: a 429 of its own holds no order, cancel or read of the mode's back (the mode's cooldown keeps it quiet: watch_cooling).
        # Nor is such a 429 noted against the key's pace (counts_refusals): in the offline demonstration of 01-01 three of them cut the
        # mode's orders' pace from 1,360 a minute to 1,088 until a restart, and where the order reads have a pace of their own (4,000 a
        # minute, production) one would have taken that from them for an hour. Nothing goes out on it while the switch is off
        self.watch_api = safe_api(live.API_BASES[owner.config.live_chain], key, owner.live.wallet)
        self.watch_api.counts_refusals = False
        # ...and the new protocol's list on one more (the independent review, 01-01: a 429 of that list cooled the one client for twenty
        # seconds, and Predict's own list was asked ten times in three minutes, not a hundred and eighty)
        self.watch_api2 = safe_api(live.API_BASES[owner.config.live_chain], key, owner.live.wallet)
        self.watch_api2.counts_refusals = False
        self.watch = Watch(self)
        # ...and the rule taker's own key, borrowed while that taker is idle (lender): a second budget for this mode's reads, its
        # snapshot and its placements. Only a key that is the rule taker's alone (not this mode's, not the bot's)
        self.lending = getattr(owner, "key_lending", None) or KeyLending(owner)  # the bot's (the orderbook feed borrows by it too); a stand-in owner: this mode's own
        lend_key = self.lending.key()
        self.lent_api: Any = None
        self.lent_snap_api: Any = None  # ...the snapshot's pages there on a client of their own, behind what else is borrowed (leave: LEND_SNAPSHOT_LEAVE)
        if lend_key and lend_key != key:
            self.lent_api = safe_api(live.API_BASES[owner.config.live_chain], lend_key, owner.live.wallet, self.before_send, self.lending)
            self.lent_api.patient = self.lent_api.low = True  # behind the rule taker's own requests there (PredictPacer.LOW_RESERVE)
            self.lent_snap_api = safe_api(live.API_BASES[owner.config.live_chain], lend_key, owner.live.wallet, None, self.lending)
            self.lent_snap_api.patient = self.lent_snap_api.low = True
            self.lent_snap_api.leave = LEND_SNAPSHOT_LEAVE
        self.lent_made = self.lent_api  # (the tests put their own in: used whatever the api)
        # 1.154.59: PREOPEN_API_KEYS — further keys for this mode alone (the user: "预挂有几把 key 可以用，然后看怎么用可以性能最高"). Predict
        # limits each key by itself, so each is another budget: what goes "through" (the listings' probes, the placements, the
        # re-reads, the final reads) goes out on one of them when the mode's first key has no token this instant — before the
        # rule taker's, which is only lent while that taker idles. A client a key, its cooldown its own (a 429 there stops
        # nothing on the others), its orders patient: within the key's pace, never borrowed ahead
        self.more: list[Any] = []
        self.more_cancel: dict[int, Any] = {}  # id(a further key's client) -> that key's client for a cancel (cancel_now): not patient, the same cooldown
        for extra in getattr(owner.config, "preopen_api_keys", ()) or ():
            extra = str(extra or "")
            if not extra or extra in (key, lend_key, str(owner.config.predict_api_key or "")) or any(extra == other.api_key for other in self.more):
                continue
            client = safe_api(live.API_BASES[owner.config.live_chain], extra, owner.live.wallet, self.before_send)
            client.patient = True
            client.gate = asyncio.Semaphore(FIRST_PARALLEL)
            self.more.append(client)
            self.more_cancel[id(client)] = safe_api(live.API_BASES[owner.config.live_chain], extra, owner.live.wallet, None, client)
            self.more_cancel[id(client)].gate = asyncio.Semaphore(CANCEL_SLOTS)  # (1.155.41: as the mode's own cancel client — cancel_now sends there while that one cools down)
        self.more_made = list(self.more)  # (the tests put their own in: used whatever the api)
        self.more_off: dict[int, tuple[float, str]] = {}  # id(client) -> (monotonic until, why): a key that refused a request outright (more_refused)
        self.more_warm: asyncio.Task | None = None  # those clients' sign-ins, kept fresh (more_keep_warm)
        self.more_warmed = -1e9
        self.more_warm_error = ""
        self.firsts_waiting = 0  # fresh listings' first-level orders waiting for a token on the mode's keys: the other requests let them go first (lane_wait)
        # 1.154.60: Predict's limits for the key's app given (core.preopen_paces): the mode's orders and its reads each at their own
        # pace on its first key — and its own concurrency by them (fast_*). Not given: (0, 0), everything as it was
        # 1.154.64: neither limit given — Predict's own, as its answers on the key said them by now (the controller before this one,
        # in this process); none yet (a fresh start): taken a few seconds on, from the first answers (auto_limits, run)
        # 1.155.10 (outside audits, 12-04: B P1-07): taken afresh by each controller — the one before this one's were kept for the
        # process's life whatever the answers said since (a settings save, a crash, the mode switched back on: a first look that
        # read wrong stood till a restart). Not said now (no order or cancel answered in half an hour): waited for as at a start
        forgot = bool(own_key) and core.PREOPEN_AUTO_LIMITS.pop(own_key, None) is not None
        if own_key and (core.preopen_auto_freeze(owner.config) or forgot):
            core.set_predict_rates(owner.config)
        self.trade_pace, self.read_pace = core.preopen_paces(owner.config) if own_key else (0.0, 0.0)
        self.auto_task: asyncio.Task | None = None
        self.auto_missed = False  # the first answers did not say the limits within AUTO_WAIT_S (auto_limits)
        self.extra_workers: list[asyncio.Task] = []  # placement workers started once the limits were known (go_fast)
        self.workers_started = 0
        # ...and Predict's refusals at those paces (fast_watch): the latest 429 of each bucket already looked at — those from
        # before this controller are not its own to answer (the cut they made, if any, is in the paces above)
        self.refusals_seen: dict[str, float] = {bucket: self.refusal_last(bucket)[0] for bucket in ("trade", "read")} if self.fast() else {}
        if self.fast():
            for client in (self.api, self.first_api):  # (the mode's low client and the fresh listings': their gates as wide as the paces need)
                reads = self.fast_reads()
                client.read_gate, client.gate = asyncio.Semaphore(reads), asyncio.Semaphore(reads + self.place_workers() * 2)
        self.lent_at: collections.deque = collections.deque(maxlen=4096)  # monotonic times of the requests that went out on the borrowed key (lent_last)
        self.lent_snapshot_slow = -1e9  # monotonic: when a snapshot begun on the borrowed key was last given up as too slow there (snapshot_lane)
        self.snapshot_where = ""        # where the last snapshot was read, and why there (the status)
        self.lent_warm: asyncio.Task | None = None  # the sign-in on that key, kept fresh while it may be borrowed (lent_keep_warm)
        self.lent_warmed = -1e9
        self.lent_warm_error = ""  # why this mode's sign-in on that key last failed (tried again LEND_WARM_S on; the orderbook feed needs none and borrows on)
        self.first_warm: asyncio.Task | None = None  # the fresh listings' client's sign-in, kept fresh (first_keep_warm, 1.154.33)
        self.first_warmed = -1e9
        self.own_warm: asyncio.Task | None = None  # ...and the sign-ins of the mode's other clients on its key (own_keep_warm, 1.155.47)
        self.own_warmed: float | None = None
        for client in (self.api, self.cancel_api, self.snap_api, self.first_api, self.lent_api, self.lent_snap_api):
            if client is not None:
                client.ORDERS_PAGE = int(getattr(owner.config, "live_orders_page", 50) or 50)  # LIVE_ORDERS_PAGE: fewer pages a snapshot (1.136.1)
        self.settling: dict[str, asyncio.Task] = {}
        self.settle_gate = asyncio.Semaphore(2)
        # the withdrawn pairs' final reads (launch_reconcile) have their own two: thousands of them never starve the monitors and settlements (1.141.0);
        # 1.154.60: as many as the reads' pace carries where Predict's limits are given (fast_verify)
        self.reconcile_gate = asyncio.Semaphore(self.fast_verify())
        # pairs a batch withdrawal holds: the loop leaves them to it (1.141.0). 1.155.18 (the sixth outside audit, P2-05): counted — two
        # withdrawals over the same pair (a big one beside the loop, a halt's, an operator's) each hold it; the first to end took it off
        # for the other, still under way (a set): the loop sent its removals again beside it
        self.bulk_slugs: collections.Counter = collections.Counter()
        self.bulk_task: asyncio.Task | None = None  # the closing pairs' withdrawal in batches (a settings change: many at once), beside the loop
        # 1.155.44 (the read-only audit, P2-004): the cancellation loop's own withdrawals under way, each a task (beside) -> its pairs; and the
        # pairs a one-try withdrawal has asked for and not heard of yet (asked_lately): slug -> (when it was sent, whose mark)
        self.asides: dict[asyncio.Task, list[dict]] = {}
        self.asking: dict[str, tuple[int, object]] = {}
        self.portion: set[str] = set()  # ...the pairs of a stopped card due() handed out this turn, not at their cancel time yet
        self.portion_task: asyncio.Task | None = None  # ...and the withdrawal of the last such portion
        self.singles = asyncio.Semaphore(CANCEL_SINGLES)
        self.trail = PriceTrail()  # 1.155.53: BTC's price over the last minutes, while 急涨急跌时撤掉一边 is on (check_surge)
        self.surge_read_ms, self.surge_wait_ms, self.surge_error = 0, SURGE_READ_MS, ""  # ...its next read of the candles at the soonest, the wait after one, why the last failed (read_btc)
        # ...the round looked at last, its looks and those without a price, the rounds on end that were mostly such, whether the owner knows (price_dark)
        self.surge_start, self.surge_looks, self.surge_dark, self.surge_told = 0, [0, 0], 0, False
        self.bulk_progress: dict = {}  # the batch withdrawal under way (live.remove_in_batches), for the status
        self.bulk_last: dict = {}  # ...and the last one's figures
        self.winding = ""  # why the mode winds down (switched off with orders out): every order withdrawn, the final fills read, then it stops itself
        self.winding_since = 0
        self.rest_clear_ms = 0  # winding down: since when nothing of this mode can rest on the book (the final reads have FINALS_WAIT_MS)
        self.wound_told = False  # ...and the operator told that every order is withdrawn (once: the wind-down may go on for the filled windows' results)
        self._remove_limit: Any = None  # the measured batch when the owner keeps none (the tests' owner)

    def now(self) -> int:
        return self.owner.market.now_ms()

    @property
    def error(self) -> str:
        return self._error

    @error.setter
    def error(self, text: str) -> None:
        """The latest problem (the status line); each new one kept with its time (/preopen check) and announced once in a while."""
        text = str(text or "")
        fresh = text and text != self._error
        self._error, self.error_ms = text, self.now() if text else 0
        if fresh:
            self.errors.append((self.now(), text))
            # 1.154.60: one notice a kind of problem, whatever figures it carries — keyed by the text with its numbers taken out. A
            # cooldown's "（20 秒后重试）", "（19 秒后重试）" … and "扫描 <window>：…" were each a key of their own, so each went
            # out: a 429 made a dozen messages in its twenty seconds (a simulation of the limits given too high: 130 in ten minutes)
            self.notify(f"⚠️ 开盘前预挂：{text}", key="preopen:error:" + NOTICE_FIGURES.sub("#", text)[:40])

    def error_text(self) -> str:
        """最近问题, with when it was last met (1.155.50: one long over read as the state now), or 无."""
        return f"{self.error}（{when(self.error_ms, self.now())}）" if self.error else "无"

    def notify(self, text: str, key: str = "") -> bool:
        """A line to the administrator's chats (LiveBot.live_notify: a keyed notice repeats at most every LIVE_NOTE_SECONDS); whether a
        chat was given it (1.155.21: the reconcile's notice is told again when none was)."""
        send = getattr(self.owner, "live_notify", None)
        if send is not None:
            with contextlib.suppress(Exception):
                return bool(send(text, key=key))
        return False

    def asks(self) -> bool:
        """Whether a write is put to the file now. 1.155.46 (the tenth outside review, P1-005): not while another program holds its lock
        and its next try (write_again_ms) is still ahead — each write asks for WRITE_BUSY_MS of the event loop, and a withdrawal of
        many windows, a ladder moved, a batch's answers make dozens in one turn. Any other refusal answers at once: asked every time."""
        return not (self.unwritten_ms and "locked" in self.unwritten_why and self.now() < self.write_again_ms)

    def keep(self, rows: dict | list[dict] = (), force: bool = False) -> bool:
        """What has happened to these records already, written down (Ledger.keep) — whether it is. 1.155.43 (a whole-project audit,
        P2-010): every write of this mode but a pair's first goes through here (place_pair: no order without its record).
        ``force``: the file asked whatever it said last (the last try before it is closed)."""
        real = bool(rows) or self.ledger.owes  # (an empty write is none: it says nothing about the file)
        if real and not force and not self.asks():
            self.ledger.note(rows)
            return False
        error = self.ledger.keep(rows)
        if real:
            self.wrote(error)
        return error is None

    def drop(self, slug: str) -> None:
        """A record of which nothing was ever sent, gone (Ledger.drop)."""
        self.wrote(self.ledger.drop(slug, self.asks()))  # (the file not asked: no error, but owed — for wrote no good news)

    def move(self, moves: list[tuple[str, str]]) -> None:
        """Records under new keys (Ledger.move); none to move says nothing about the file (keep). 1.155.55: with the mark of one being
        withdrawn (cancel_pair: /live cancel <id> between two portions of a level move) — left on the old key, it had the level that
        stands there now passed over by every retry and read until the next start."""
        error = self.ledger.move(moves, self.asks())
        if held := [move for move in moves if move[0] in self.cancelling]:
            self.cancelling.difference_update(old for old, _ in held)
            self.cancelling.update(new for _, new in held)
        if moves:
            self.wrote(error)

    def wrote(self, error: Exception | None, said: str = "") -> None:
        """What the ledger answered to a write: its error (``said``: in the writer's own words), or None. While it cannot be written
        the orders rest and are withdrawn at their time as ever, nothing new goes out (hold), and the write is tried again (write_again).
        1.155.46 (P1-005): another program's lock is told once it has lasted LOCK_WAIT_MS — a write no longer waits a short one out,
        so a lock of a tenth of a second is refused as well, and written half a second on."""
        if error is None:
            if self.unwritten_ms and not self.ledger.owes:
                LOG.warning("开盘前预挂：记录又写得进数据库了（断了 %.0f 秒），欠下的改动已补记", (self.now() - self.unwritten_ms) / 1000)
                self.unwritten_ms, self.unwritten_why = 0, ""
            return
        why, now = core.clean_error(error) or type(error).__name__, self.now()
        if not self.unwritten_ms:
            self.unwritten_ms, self.write_wait_ms = now, WRITE_RETRY_MS
            LOG.warning("开盘前预挂：记录写不进数据库（%s）：挂着的单留着、撤单照常，先不挂新的，写得进去时补记", why)
        self.unwritten_why, self.write_again_ms = why, now + self.write_wait_ms
        if "locked" in why and now - self.unwritten_ms < LOCK_WAIT_MS:
            return
        self.error = said or f"记录写不进数据库（{why}）：挂着的单留着、撤单照常，先不挂新的，写得进去时自动补记"

    def take_over(self, owed: dict[str, Any], since_ms: int = 0, why: str = "") -> None:
        """1.155.43, what the last controller leaves to this one (LiveBot.preopen_start). ``since_ms``, ``why``: its file refused its
        writes and is not taken to accept this one's — nothing new until one has gone through, asked for at the first turn. ``owed``:
        the settings rows that file never took (Ledger.owed), or a pause given while the mode had no controller
        (LiveBot.preopen_pause_now): in force here from the start — what this one read off the file is older — and written.
        1.155.46: with the records it never took, this ledger's since its constructor (Ledger.inherit)."""
        if since_ms:
            self.unwritten_ms, self.unwritten_why = since_ms, why
        if "paused" in owed:
            self.manual_pause = bool(owed["paused"])
        if LOSS_STOP_KEY in owed:
            self.loss_rec = dict(owed[LOSS_STOP_KEY])
        if CARD_STOP_KEY in owed:
            self.card_stops = {key: dict(rec) for key, rec in owed[CARD_STOP_KEY].items()}
            self.mark_card_stops()
        mine = {"paused": self.manual_pause, LOSS_STOP_KEY: self.loss_rec, CARD_STOP_KEY: self.card_stops}
        self.ledger.owed.update({name: mine[name] for name in owed if name in mine})
        self.keep()

    def write_again(self, now: int) -> None:
        """Every turn of the cancellation loop, after its withdrawals: a ledger that could not be written tried again when its time
        has come — what is unwritten; with nothing waiting (a placement's record, taken back) a value of its own."""
        if not self.unwritten_ms or now < self.write_again_ms:
            return
        self.write_wait_ms = min(self.write_wait_ms * 2, WRITE_RETRY_MAX_MS)
        self.wrote(self.ledger.keep() if self.ledger.owes else self.ledger.writable(now))

    def unwritten_text(self, now: int) -> str:
        """/preopen's line while the ledger cannot be written, "" when it can."""
        if not self.unwritten_ms:
            return ""
        waits = f"，{owed}等着补记" if (owed := self.ledger.owed_text()) else ""
        return (f"⚠️ 记录写不进数据库：已 {max(0, now - self.unwritten_ms) // 1000} 秒（{self.unwritten_why}）{waits}。挂着的单留着、到点照撤，"
                "先不挂新的（没有记录就不发单）；写得进去后自动补记、接着挂")

    def reconciling(self) -> bool:
        """1.155.21: whether the hourly reconcile runs (PREOPEN_RECONCILE, on unless set off)."""
        return bool(getattr(self.owner.config, "preopen_reconcile", True))

    async def reconcile_loop(self) -> None:
        """1.155.21 对账: Reconcile.run an hour apart, the first RECONCILE_FIRST_S after the start (the adoption and the first account
        snapshot go first). A pass that fails is said on /preopen and the next one reads again; it never ends the mode."""
        await asyncio.sleep(RECONCILE_FIRST_S)
        while not self.stopped():
            try:
                await self.recon.run(self.now())
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.recon.error = core.clean_error(error) or type(error).__name__
                LOG.warning("预挂对账没对成：%s", self.recon.error)
            await asyncio.sleep(RECONCILE_EVERY_S)

    def archive(self, now_ms: int) -> None:
        """The old finished quotes that filled nothing leave the working records (Ledger.archive_old, Audit
        PRE-LEDGER-GROWTH) — at a start, before anything is read off them, and every ARCHIVE_EVERY_MS from the cancellation
        loop. Never raises: a ledger that cannot take the move (a full disk) keeps every record where it was, the problem
        is said and the next pass tries again — the quotes and the withdrawals do not wait on this."""
        self.archived_ms = now_ms
        try:
            moved = self.ledger.archive_old(now_ms)
        except Exception as error:
            why = core.clean_error(error) or type(error).__name__
            LOG.warning("开盘前预挂旧记录归档失败：%s", why)
            if "locked" in why:
                # 1.155.46 (P1-005): another program's lock is not waited out any more (WRITE_BUSY_MS): once more a minute on, nothing said —
                # one that lasts is told by the records' own writes (wrote)
                self.archived_ms = now_ms - ARCHIVE_EVERY_MS + 60_000
                return
            self.error = f"旧记录归档失败：{why}（记录原样保留，不影响挂单和撤单，{ARCHIVE_EVERY_MS // 60_000} 分钟后再试）"
            return
        if moved:
            LOG.info(MOVED_WORD, moved, len(self.ledger.rows))

    def purge(self, now_ms: int) -> None:
        """1.155.10 (outside audits, 12-04: B P2-07): the archive's records of windows over PURGE_AFTER_MS old deleted, their counts
        kept (Ledger.purge_archive) — from the cancellation loop, after its due cancels, PURGE_BUDGET_S a pass at most. Never
        raises: a ledger that cannot take it keeps every record where it was, and the next pass tries again."""
        self.purged_ms = now_ms
        try:
            gone = self.ledger.purge_archive(now_ms)
        except Exception as error:
            LOG.warning("开盘前预挂归档明细清理失败：%s", core.clean_error(error) or type(error).__name__)
            return
        if gone:
            LOG.info("开盘前预挂：归档里开场超过 %d 天的 %d 条记录删掉明细、只留计数（复盘的记录数、场次数不变）", PURGE_AFTER_MS // core.DAY_MS, gone)

    def note_cooldown(self) -> None:
        """A cooldown beginning (a 429 on any client sharing it) is counted and announced."""
        why = self.cooldown()
        if why and not self.in_cooldown:
            self.limited_at.append(self.now())
            self.notify(f"⚠️ 开盘前预挂：{why}（24 小时内第 {sum(1 for t in self.limited_at if self.now() - t <= core.DAY_MS)} 次）", key="preopen:429")
        self.in_cooldown = bool(why)

    def stuck_pairs(self, now_ms: int) -> list[dict]:
        """The withdrawn pairs not cleared STUCK_MS past their cancel time: a cancel or a read that keeps failing, an order in doubt.
        A filled pair waiting on Predict's settlement (settle_wait) with both sides read to the end is not stuck before
        SETTLE_WAIT_MAX_MS past its end (1.154.81; 1.154.82: only then — waiting_settle)."""
        def late(p: dict) -> bool:  # a pair with a fill waits for the result (FILL_SETTLE_MS past the start); one without should clear in minutes
            filled = any(float(o.get("filled") or 0) > 0 for o in p["orders"].values())
            if filled and waiting_settle(p):  # 1.154.81: its market read, Predict not done with it — waiting on Predict, not stuck
                return now_ms > settle_from(p) + SETTLE_WAIT_MAX_MS
            return now_ms > (settle_from(p) + FILL_SETTLE_MS - 15 * 60_000 if filled else int(p.get("cancel_ms") or 0) + STUCK_MS)
        return [p for p in self.ledger.pending() if not p.get("accounted") and p["phase"] != "active" and late(p)]

    def settle_waiting(self, now_ms: int) -> list[dict]:
        """1.154.81: the filled pairs waiting on Predict to settle their market (settle_pair's settle_wait), not stuck yet: the
        check lists them apart — the market's status then, and how long they have waited. 1.154.82: both sides read to the end
        (waiting_settle), as the check's words say."""
        stuck = {id(p) for p in self.stuck_pairs(now_ms)}
        return [p for p in self.ledger.pending() if not p.get("accounted") and waiting_settle(p) and id(p) not in stuck
                and any(float(o.get("filled") or 0) > 0 for o in p["orders"].values())]

    def refusal_context(self, pair: dict, refused: dict) -> dict:
        """1.154.81 (the owner: 先加核对，再决定): what stood beside an order Predict invalidated once on the book — the money this mode's
        orders on the same market were bidding, both sides and every level (the unfilled part of each order still out, the refused
        one counted as it stood), and the USDT balance of the last account snapshot. The question it is to answer: does Predict
        refuse a market's bids past the balance (BTC 5-minute's seven levels on both sides: $1,388, against $1,029)?"""
        return {"at": self.now(), "usd": self.market_bids(pair, refused), "balance": round(float(self.balance), 2),
                "age_s": (self.now() - self.account_at) // 1000 if self.account_at else None,
                "name": str(pair.get("name") or pair.get("slug") or ""), "level": int(pair.get("level") or 0)}

    def market_bids(self, pair: dict, refused: dict | None = None, pending: bool = False) -> float:
        """The money this mode's orders on ``pair``'s market are bidding: both sides and every level, the unfilled part of each
        order still out (``refused``: one Predict just invalidated, counted as it stood) — refusal_context's figure. 1.154.82:
        found by the window's own level keys (Ledger.tries: each level's records, superseded attempts included), not a walk of
        every working record: asked at every placement too now (note_placed)."""
        mid = str(pair.get("market_id") or "")
        if not mid:
            return 0.0
        if not self.ledger.in_step():
            self.ledger.reindex()
        window, usd = window_of(pair), 0.0
        for level in range(core.PREOPEN_MAX_LEVELS):
            for slug in self.ledger.tries.get(window if not level else f"{window}#{level}", {}):
                p = self.ledger.rows.get(slug)
                if p is None or p.get("accounted") or str(p.get("market_id") or "") != mid:
                    continue  # (an accounted record has no order out)
                price, shares = pair_quote(p)
                for o in (p.get("orders") or {}).values():
                    if o is refused or o.get("state") in (MAY_REST if pending else ("open", "placing", "unknown")):  # (1.154.83: ``pending``, one on its way too)
                        usd += price * max(0.0, shares - float(o.get("filled") or 0))
        return round(usd, 2)

    def room_problem(self, c: dict, pair_usd: float) -> str:
        """1.154.83 (PREOPEN_BALANCE_CAP): why a level is held back for the balance — its market's bids (this mode's, both sides, every
        level, an order on its way included: market_bids) with its own pair would pass the USDT balance of the latest account snapshot —
        "" when it fits, the cap is off or no snapshot is in. Predict invalidates a market's bids past the balance; held, the level is
        looked at again BALANCE_RETRY_MS on and placed once the market has room, the levels nearest the market first (queue_rank)."""
        if not getattr(self.settings, "balance_cap", True) or not self.account_at or float(self.balance) <= 0:
            return ""
        bids, usable = self.market_bids(c, pending=True), self.usable_balance()  # (1.155.18, P2-10: less the fills since the balance's read)
        if bids + pair_usd > usable + 1e-9:
            return f"这一场挂单合计会到 ${bids + pair_usd:,.0f}，超过余额 {self.usable_words(usable, '${:,.0f}')}"
        return ""

    def weekend_line(self) -> str:
        """The status's weekend clause (PREOPEN_WEEKEND; 1.154.87 PREOPEN_WEEKEND_MARKETS, the cards picked): "" when the weekend is
        quoted as any day."""
        span = f"北京时间周六 00:00 到周一 {WEEKEND_END_HOUR:02d}:00 开始的场次"
        if not self.settings.weekend:
            return f"；周末不挂（{span}）"
        names = weekend_cards(self.settings)
        if names is None:
            return ""
        if self.settings.weekend_pick is None:
            return f"；周末只挂 BTC（{span}只挂 BTC 的卡）"
        if not names:
            return f"；周末一张都不挂（{span}：“周末挂哪几张卡”点亮的卡都没在“预挂哪几张卡”里点亮）"
        return f"；周末只挂 {'、'.join(names)}（{span}只挂这几张卡）"

    def off_hours_line(self) -> str:
        """1.155.48: the status's clause of the hours not quoted (PREOPEN_OFF_HOURS); "" with none."""
        return f"；每天北京时间 {core.day_spans_text(spans)} 开始的场次不挂" if (spans := self.settings.off_hours) else ""

    def weekend_now(self) -> str:
        """The status's line while it is the weekend and the weekend holds back cards that are lit ("" else). 1.155.52: by when the rounds
        start, as the rule goes (weekend_ok) — "不挂新场次，周一 08:00 起恢复" read as nothing placed until then, and Monday's rounds from
        08:00 on are placed from Sunday 08:00, their usual day ahead (PREOPEN_AHEAD_MINUTES; the furthest of the cards held back)."""
        now = self.now()
        back = [key for key in self.settings.markets if not weekend_ok(self.settings, key, now)]
        if not back:
            return ""
        end = dt.datetime(2026, 1, 5, WEEKEND_END_HOUR)  # (a Monday, any: the day of the week and the hour are what is said)
        first = end - dt.timedelta(minutes=max(self.settings.timing(key).ahead_minutes for key in back))
        held = f"周一 {end:%H:%M}（北京时间）前开始的场次不挂；之后开始的照常提前挂，最早从{core.WEEKDAYS[first.weekday()]} {first:%H:%M} 起"
        if not self.settings.weekend:
            return f"\n周末不挂：现在是周末，{held}"
        if self.settings.weekend_pick is not None and not weekend_cards(self.settings):
            return f"\n周末一张都不挂：现在是周末，{held}"
        return f"\n{weekend_words(self.settings)}：现在是周末，其他卡{held}"

    def room_line(self) -> str:
        """1.154.83: the levels held back for the balance (PREOPEN_BALANCE_CAP), a line of the status; "" with none."""
        for slug in [s for s in self.room_held if s not in self.parked and s not in self.queued]:
            del self.room_held[slug]  # (placed, or dropped: no longer waiting)
        if not self.room_held:
            return ""
        _, why, name = max(self.room_held.values())
        return (f"\n等余额：{len(self.room_held)} 档先不挂——挂上后这一场两边挂单合计会超过余额，Predict 会作废；余额够了再挂（每分钟看一次，"
                f"靠近市场价的档先挂）。如 {name}：{why}。补 USDT 或调小份数就能多挂上（控制台“一场挂单不超过余额”可关）")

    def note_placed(self, pair: dict) -> None:
        """1.154.82 (an outside audit, 11-28): a level on the book, both sides confirmed, into refusal_line's table — by whether its
        market's bids (market_bids, its own included) were past the USDT balance of the last account snapshot as it went out. The
        answer goes on the record (bids_over), for a refusal of it to be counted the same way (note_refused)."""
        over = self.market_bids(pair) > float(self.balance) + 1e-9
        pair["bids_over"] = over
        self.refusal_table["placed_over" if over else "placed_under"] += 1

    def note_refused(self, pair: dict, ctx: dict, why: str) -> None:
        """1.154.82 (an outside audit, 11-28): a deferred refusal into refusal_line's table, by its level's bids_over as it was placed
        (note_placed) — the rates compared are of the levels placed. Apart: one whose record says it was a post-only crossing
        (``why``: the reason fields, as refusal_kind reads an outright refusal's answer), and one of a level placed before this
        start (its placement is in no count here)."""
        if why and refusal_kind(why).startswith("post-only"):
            ctx["crossing"] = True
            self.refusal_table["crossing"] += 1
        elif isinstance(pair.get("bids_over"), bool) and int(pair.get("placed_ms") or 0) >= self.started_ms:
            ctx["placed_over"] = pair["bids_over"]
            self.refusal_table["refused_over" if pair["bids_over"] else "refused_under"] += 1
        else:
            self.refusal_table["before"] += 1

    def queue_soon(self, pair: dict) -> None:
        """1.154.90: a record of a window found at its listing (fresh) now resting on both sides: its window's book read (look_queue),
        the levels resting together counted on one read. 1.154.92: each record waits by its own key (queue_wait) until a read
        counts it — the one read a window, asked for by the first record to rest, counted only those resting by then: the deeper
        levels go out beside the first, and a first level whose orders were still on their way was never read (11-30: 9 windows
        of 20 盘口还没读). A record resting while a read is out is read in the next round, at once after it."""
        window = str(pair.get("window") or window_of(pair))
        if not pair.get("market_id"):
            return
        self.queue_wait.setdefault(window, set()).add(str(pair["slug"]))
        if (task := self.queue_looks.get(window)) is not None and task.done():
            del self.queue_looks[window]  # (a round that has ended: another for this record)
        self.look_once(self.queue_looks, window, lambda: self.look_queue(window, str(pair["market_id"])))

    def look_once(self, looks: dict, window: str, make: Any) -> None:
        """A window's book read started once (queue_looks, open_looks: window -> its task); past QUEUE_LOOKS_KEPT the finished ones
        are let go, the oldest first."""
        if window in looks:
            return
        if len(looks) >= QUEUE_LOOKS_KEPT:
            for key in [k for k, task in looks.items() if task.done()][:QUEUE_LOOKS_KEPT // 4]:
                del looks[key]
        looks[window] = asyncio.create_task(make(), name="preopen-queue-look")

    async def read_book(self, market_id: str) -> tuple[Any, str]:
        """A market's order book on the mode's low traffic (never ahead of an order): (the answer, "") or (None, why not)."""
        try:
            answer = await self.through(self.api, lambda api: api.call("GET", f"/markets/{core.path_seg(market_id)}/orderbook"))
        except asyncio.CancelledError:
            raise
        except Exception as failure:
            return None, core.clean_error(failure) or type(failure).__name__
        data = answer.get("data", answer) if isinstance(answer, dict) else None
        if not isinstance(data, dict) or ("bids" not in data and "asks" not in data):
            return None, "订单簿格式异常"
        return answer, ""

    def window_rows(self, window: str) -> list[dict]:
        """A window's records, every level and attempt (the ledger's index: Ledger.tries)."""
        if not self.ledger.in_step():
            self.ledger.reindex()
        out = []
        for level in range(core.PREOPEN_MAX_LEVELS):
            for slug in self.ledger.tries.get(window if not level else f"{window}#{level}", {}):
                if (p := self.ledger.rows.get(slug)) is not None:
                    out.append(p)
        return out

    def queue_waiting(self, window: str, market_id: str) -> set[str]:
        """The window's records still waiting for their book read (queue_wait), those no longer to be counted let go first: gone or
        renamed (a re-quote), counted already, not fresh, of another market."""
        waiting = self.queue_wait.get(window)
        if not waiting:
            return set()
        present = {str(p["slug"]): p for p in self.window_rows(window)}
        for slug in list(waiting):
            p = present.get(slug)
            if p is None or p.get("queue") or not p.get("fresh") or str(p.get("market_id") or "") != market_id:
                waiting.discard(slug)
        return waiting

    async def look_queue(self, window: str, market_id: str) -> None:
        """1.154.90 (the owner: "挂最新的场次 前面有多少人提前挂好了"): the book of a window just listed and placed, read once —
        what stood ahead of each of its fresh records resting by then (queue_figures) goes on the record as ``queue``, with when
        the read went out (``at``) and how long its answer took (``ms``); a read that fails leaves its reason (``error``). On
        the mode's low traffic: never ahead of an order. One read a window, a minute's worth at the most of the listings."""
        try:
            while self.queue_waiting(window, market_id):  # 1.154.92: a round a read, until every record waiting is counted
                asked = self.now()
                answer, error = await self.read_book(market_id)
                took = self.now() - asked
                waiting = self.queue_waiting(window, market_id)
                present = {str(p["slug"]): p for p in self.window_rows(window)}
                rows = [present[s] for s in sorted(waiting) if 0 < int(present[s].get("placed_ms") or 0) <= asked]
                if rows:  # (the rest rested while this read was out: the next round's)
                    # every record of the window on the book by then — one counted in an earlier round too: our own shares there, not
                    # somebody's ahead (queue_figures' ours_above); figures go on the waiting ones alone
                    resting = [p for p in present.values() if str(p.get("market_id") or "") == market_id and 0 < int(p.get("placed_ms") or 0) <= asked]
                    figures = {} if error else queue_figures(answer, resting)
                    for p in rows:
                        p["queue"] = {"at": asked, "ms": took, **(figures.get(p["slug"]) or {"error": error or QUEUE_UNSIDED})}
                        waiting.discard(str(p["slug"]))
                    self.keep(rows)
        finally:
            if not self.queue_wait.get(window):
                self.queue_wait.pop(window, None)

    async def look_open(self, window: str, market_id: str) -> None:
        """1.154.91 (the owner, with a brief on pre-open queues: "开盘剩多少"): the book of a fresh window read once more as its
        matching is first seen on (note_open) — what stands ahead of each of its fresh records still resting then goes on the
        record as ``queue_open``: queue_figures' figures, and by side ``left`` — at most this many of the shares at our price
        are still before ours: no more than stood there as ours came on (the queue's figure; orders after ours join behind it)
        nor than stand there now besides ours; 0 once ours has a fill (all before it at that price went first)."""
        asked = self.now()
        answer, error = await self.read_book(market_id)
        took = self.now() - asked
        rows = [p for p in self.window_rows(window) if p.get("fresh") and str(p.get("market_id") or "") == market_id
                and p["phase"] == "active" and not p.get("queue_open")]
        if not rows:
            return
        figures = {} if error else queue_figures(answer, rows)
        for p in rows:
            got = figures.get(p["slug"])
            p["queue_open"] = {"at": asked, "ms": took, **(queue_left(p, got) if got else {"error": error or QUEUE_UNSIDED})}
        self.keep(rows)

    def sniffing(self) -> bool:
        """1.154.93: whether a card's next window is awaited — entered the range SNIFF_WINDOW_MS ago at the most, not listed yet (the
        sniffer reads then; a card never listed is not read for past that)."""
        now = self.now()
        return any(0 <= now - entered <= SNIFF_WINDOW_MS for entered in self.awaiting.values())

    async def sniff_loop(self) -> None:
        while not self.stopped():
            await self.sniff_tick()
            await asyncio.sleep(SNIFF_S)

    async def sniff_tick(self) -> None:
        """A round of the sniffer while a window is awaited, the mode not held and no rest under way; a read answered otherwise than
        with a market or a 404 ends it, and rounds rest SNIFF_REST_S (said in /preopen 排队)."""
        if not self.sniffing() or self.blocked() or time.monotonic() < self.sniff_rest_until:
            return
        try:
            await self.sniff_round()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.sniff_stats.update(error=core.clean_error(error) or type(error).__name__, error_at=self.now())
            self.sniff_rest_until = time.monotonic() + SNIFF_REST_S

    def top_market_id(self) -> int:
        """The highest market id among the records (the sniffer's start before a listing has been read)."""
        return max((int(p["market_id"]) for p in self.ledger.rows.values() if str(p.get("market_id") or "").isdigit()), default=0)

    async def sniff_round(self) -> None:
        """1.154.93: the SNIFF_SPAN ids above the highest known read side by side; those found kept (note_sniffed) and the ids after
        them read at once — SNIFF_BURST at the most a round."""
        self.id_top = self.id_top or self.top_market_id()
        if not self.id_top:
            return
        self.sniff_stats["rounds"] += 1
        looked = 0
        while looked < SNIFF_BURST:
            ids = [self.id_top + k for k in range(1, SNIFF_SPAN + 1)]
            looked += len(ids)
            got = await asyncio.gather(*(self.sniff_read(i) for i in ids))
            found = [(i, m) for i, m in zip(ids, got) if m is not None]
            if not found:
                return
            for i, market in found:
                self.note_sniffed(i, market)
            self.id_top = max(self.id_top, *(i for i, _ in found))

    async def sniff_read(self, market_id: int) -> dict | None:
        """A market by its id on the mode's low traffic: its object, or None for a 404 (none by that id yet)."""
        self.sniff_stats["reads"] += 1
        try:
            answer = await self.through(self.api, lambda api: api.call("GET", f"/markets/{core.path_seg(market_id)}"))
        except core.RemoteError as error:
            if "HTTP 404" in str(error):
                return None
            raise
        data = answer.get("data", answer) if isinstance(answer, dict) else None
        return data if isinstance(data, dict) and data.get("id") is not None else None

    def note_sniffed(self, market_id: int, market: dict) -> None:
        """A market read by its id: kept with when, its createdAt, status and title; its book read once (sniff_book)."""
        key = str(market_id)
        if key in self.sniffed:
            return
        self.sniff_stats["found"] += 1
        self.sniffed[key] = {"at": self.now(), "created": created_ms(market), "status": str(market.get("status") or ""),
                             "trading": str(market.get("tradingStatus") or ""), "title": str(market.get("title") or market.get("question") or "")[:80]}
        while len(self.sniffed) > SNIFF_KEPT:
            self.sniffed.pop(next(iter(self.sniffed)))
        created = self.sniffed[key]["created"]
        if created and self.now() - created > SNIFF_FRESH_MS:
            return  # (an older market, found catching up: whose orders stood on it then is not the question)
        task = asyncio.create_task(self.sniff_book(key), name="preopen-sniff-book")
        self.sniff_tasks.add(task)
        task.add_done_callback(self.sniff_tasks.discard)

    async def sniff_book(self, market_id: str) -> None:
        """A sniffed market's book, read once at once: whose orders stand on it already (none of ours: we have not seen it listed) —
        the shares bid and asked in all, and the levels."""
        answer, error = await self.read_book(market_id)
        kept = self.sniffed.get(market_id)
        if kept is None:
            return
        if error:
            kept["book"] = {"error": error}
            return
        data = answer.get("data", answer) if isinstance(answer, dict) else {}
        sides = {name: book_bids({"bids": data.get(name)}, True) for name in ("bids", "asks")}  # (each side's rows as they stand: no flip)
        kept["book"] = {"at": self.now(), "bids": float(sum((q for _, q in sides["bids"]), D(0))), "asks": float(sum((q for _, q in sides["asks"]), D(0))),
                        "levels": len(sides["bids"]) + len(sides["asks"])}

    def sniff_note(self) -> str:
        """/preopen 排队's word on the sniffer when no fresh record carries a sniff: what it has read, and its last trouble."""
        st = self.sniff_stats
        if not st["reads"]:
            return "还没开始（等下一场新场次进入 24 小时范围）"
        return (f"按编号读了 {st['reads']} 次（{st['rounds']} 轮），读到 {st['found']} 个新市场（最新编号 {self.id_top}）"
                + (f"；{day_hms(int(st['error_at']), self.now())} 出错：{st['error']}，停了 {SNIFF_REST_S / 60:.0f} 分钟再读" if st["error"] else ""))

    def queue_report(self) -> str:
        """/preopen 排队 (1.154.90): queue_text over the ledger's records."""
        return queue_text(self.ledger.rows.values(), self.now(), sniff=self.sniff_note())

    def queue_brief(self) -> str:
        """The status's 实测 clause on the fresh windows' queue (1.154.90): what stood at our first level's price as it rested,
        the latest QUEUE_REPORT windows' median — "" before any was read."""
        looked = [ps[0] for ps in fresh_windows(self.ledger.rows.values())[:QUEUE_REPORT]
                  if isinstance(ps[0].get("queue"), dict) and "up" in ps[0]["queue"]]
        if not looked:
            return ""
        same = upper_mid([float(p["queue"][side]["same"]) for p in looked for side in ("up", "down")])
        alone = sum(1 for p in looked if all(float(p["queue"][s]["same"]) == 0 and float(p["queue"][s]["better"]) == 0 for s in ("up", "down")))
        return f"新发布的场次挂上时同价位排在前面中位 {same:g} 份（{len(looked)} 场里 {alone} 场两边都是第一个；/preopen 排队 看每一场）"

    def refusal_line(self) -> str:
        """1.154.81: the refusals since the start checked against the balance (refusal_context), in a line: how many, the medians,
        and what that says ("" with none). 1.154.82 (an outside audit, 11-28): against a control. It weighed the refused levels
        alone — how many had their market's bids past the balance — and on a card whose ladder is past the balance all the time
        (BTC 5-minute's seven levels, $1,388 against $1,029) every refusal is, whatever its cause: ten post-only crossings read
        基本可以确定. The levels placed since the start are now counted by whether their market's bids were past the balance as
        they went out, and their refusals the same way (refusal_table, a 2×2 in the line): the verdict compares the two refusal
        rates (REFUSAL_*). A refusal its record says was a post-only crossing is counted apart and kept out of it."""
        xs = list(self.refusals)
        if not xs:
            return ""
        tab = self.refusal_table
        po, pu, ro, ru = tab["placed_over"], tab["placed_under"], tab["refused_over"], tab["refused_under"]
        mid = lambda v: sorted(v)[len(v) // 2]
        rate = lambda r, n: f"{round(r * 100 / n)}%" if n else "—"
        apart = "、".join(a for a in (f"Predict 写明 post-only 会吃单的 {tab['crossing']} 次" if tab["crossing"] else "",
                                       f"启动前挂出的 {tab['before']} 次" if tab["before"] else "") if a)
        text = (f"作废核对（本次启动后 {max(len(xs), ro + ru + tab['crossing'] + tab['before'])} 次"
                + (f"，{apart}另计、不算进结论" if apart else "") + "）："
                f"被作废时那一场两边挂单合计中位 ${mid([x['usd'] for x in xs]):,.0f}，当时余额中位 ${mid([x['balance'] for x in xs]):,.0f}；"
                f"挂出时这一场挂单合计超过余额的 {po} 档、被作废 {ro} 次（{rate(ro, po)}），没超过的 {pu} 档、被作废 {ru} 次（{rate(ru, pu)}）")
        if po + pu >= REFUSAL_PLACED_MIN and min(po, pu) < REFUSAL_ONE_SIDE * (po + pu):
            return text + (f"——看不出来：挂出时几乎都{'超过' if po > pu else '没超过'}余额，两种情况没法比"
                           + ("（按余额挂时超过余额的档先不挂，挂出去的本来就都没超过；看作废次数降没降）" if pu > po and getattr(self.settings, "balance_cap", True) else ""))
        if ro + ru < REFUSAL_MIN:
            return text + "——次数还少，再看一阵"
        over_rate, under_rate = ro / po if po else 0.0, ru / pu if pu else 0.0
        if pu * over_rate >= REFUSAL_EXPECT and over_rate >= REFUSAL_RATIO * under_rate:
            return text + "——基本可以确定：Predict 不许同一场的挂单合计超过余额，超出的被作废（补 USDT 或调小这张卡的份数就不会再有）"
        if min(po, pu) * max(over_rate, under_rate) >= REFUSAL_EXPECT and 2 * under_rate >= over_rate:
            # (the levels under the balance refused about as often, or more, with enough of each to tell: the balance is not it)
            return text + "——和余额关系不大：没超过余额的档位被作废得差不多一样多，原因另找"
        return text + "——还说不准，再看一阵"

    def say_one(self, tell: Any, now_ms: int) -> bool:
        """1.155.51: a notice of the housekeeping (``tell``: check_stuck, tell_taken_off). A fault in its words is logged, and stops no
        withdrawal: raised, it ended the loop that sends them at their time, and the next controller met it again. False: it raised."""
        try:
            tell(now_ms)
            return True
        except Exception as error:
            LOG.warning("开盘前预挂：一条提醒没说成（%s）：%s", getattr(tell, "__name__", "?"), core.clean_error(error) or type(error).__name__)
            return False

    def check_stuck(self, now_ms: int) -> None:
        """The stuck pairs announced, all of them in one notice: when one has become stuck since the last, ten minutes apart at the least
        (LiveBot.LIVE_NOTE_SECONDS), and every STUCK_AGAIN_MS while any is. 1.155.51: each was a notice of its own, three a minute."""
        stuck = self.stuck_pairs(now_ms)
        self.stuck_told &= {p["slug"] for p in stuck}
        if not stuck or ({p["slug"] for p in stuck} <= self.stuck_told and now_ms - self.stuck_said_ms < STUCK_AGAIN_MS):
            return
        one = lambda p: (str(p.get("name") or window_of(p)) + level_said(p)
                         + f" 撤单 {(now_ms - int(p.get('cancel_ms') or 0)) // 60_000} 分钟后仍未结清："
                         + "；".join(f"{SIDE_WORDS.get(s, s)}：{ORDER_WORDS.get(o['state'], o['state'])}" for s, o in p["orders"].items())
                         + (f"（{p['reason']}）" if p.get("reason") else ""))
        head = (f"⚠️ 预挂 {one(stuck[0])}" if len(stuck) == 1 else
                f"⚠️ 预挂有 {len(stuck)} 档撤单很久了还没结清：\n" + "\n".join(f"· {one(p)}" for p in stuck[:3])
                + (f"\n另有 {len(stuck) - 3} 档同样没结清，发 /preopen check 查看" if len(stuck) > 3 else ""))
        if self.notify(f"{head}\n会一直自动重试。最近问题：{self.error_text()}", key="preopen:stuck"):
            self.stuck_told, self.stuck_said_ms = {p["slug"] for p in stuck}, now_ms
            self.keep_times(STUCK_KEY, dict.fromkeys(sorted(self.stuck_told), now_ms))

    def kept_times(self, name: str) -> dict[str, int]:
        """What keep_times kept under ``name`` in the ledger's settings, no time later than now; {} for none, or one not as it writes them."""
        with contextlib.suppress(Exception):
            now = self.now()
            return {str(k): min(int(at), now) for k, at in (self.ledger.kept(name) or {}).items()}
        return {}

    def keep_times(self, name: str, times: dict[str, int]) -> None:
        with contextlib.suppress(Exception):  # (a ledger that cannot be written now: said once more after a restart, no worse)
            self.ledger.kept(name, times)

    def taken_again(self) -> None:
        """The orders others withdrew within the last day, from the records (note_taken_off marks them) — those not told of yet by the
        controller before this one are told of by this one."""
        now, off = self.now(), self.taken_off
        for pair in self.ledger.rows.values():
            if int(pair.get("start_ms") or 0) <= now - core.DAY_MS:
                continue  # (withdrawn before its round's start: longer ago than that. 1.155.55: most of a large ledger, at every setting saved)
            for order in (pair.get("orders") or {}).values():
                if isinstance(at := order.get("taken_off"), int) and now - at < core.DAY_MS:
                    self.taken[str(order.get("id"))] = (at, pair)
                    if at > off["upto_ms"]:
                        off["since_ms"] = off["last_ms"] = now

    def off_since(self, at: int) -> int:
        """When an order now found off the account's list left it: ``at`` — after the last notice at the earliest: that one spoke of those known
        gone by then (tell_taken_off), and a read begun before it that ends after it (minutes, with a full book) brings ones withdrawn since."""
        return max(at, self.taken_off["upto_ms"] + 1)

    def note_taken_off(self, pair: dict, order: dict) -> None:
        """1.155.51 (the third walk-through, 33): an order of a round still resting found withdrawn (monitor_pair) — on Predict's website,
        as a rule: this mode closes a round's record before it withdraws its orders (``pair``: closed while the order was being
        read, it was this mode). Marked on its record with when it left the account's list, once. Not one this mode never saw
        there: a controller that ended on a ledger it could not write withdrew without the records (remove_unrecorded)."""
        oid, now = str(order.get("id") or ""), self.now()
        if (pair["phase"] != "active" or order.get("taken_off") or oid not in self.left_list and oid not in self.listed_ids
                or self.withdrawing() or self.winding):
            return  # (paused, or winding up: nothing is placed again, nothing to say)
        order["taken_off"] = at = self.off_since(now) if oid in self.listed_ids else self.left_list[oid]  # (saved with what the look read: monitor_pair)
        self.taken[oid] = (at, pair)
        off = self.taken_off
        if at > off["upto_ms"]:  # (else: among those the last notice said were being looked at — taken_off_unread)
            off["since_ms"], off["last_ms"] = off["since_ms"] or now, now

    def taken_off_unread(self) -> int:
        """The orders of rounds still resting, by the records, that are off the account's list and whose own record has not been read since
        (monitor_pair, two at a time: thousands withdrawn at once take the better part of half an hour) — most of them withdrawn with the ones found, a few filled."""
        return sum(1 for pair in self.ledger.pending() if pair["phase"] == "active" for order in pair["orders"].values()
                   if order["state"] == "open" and order.get("id") in self.left_list and order["id"] not in self.listed_ids and not order.get("pulled"))

    def tell_taken_off(self, now_ms: int) -> None:
        """The owner told that orders withdrawn on Predict's website are placed again by the settings, and what stops that: once no more
        are found (TAKEN_OFF_QUIET_MS, TAKEN_OFF_MOST_MS), a notice every TAKEN_OFF_AGAIN_MS at the most. One of a wave (taken_off_unread):
        with how many more are being looked at — those are not told of again."""
        off = self.taken_off
        if not off["since_ms"] or now_ms - off["said_ms"] < TAKEN_OFF_AGAIN_MS or (
                now_ms - off["last_ms"] < TAKEN_OFF_QUIET_MS and now_ms - off["since_ms"] < TAKEN_OFF_MOST_MS):
            return
        if self.withdrawing() or self.winding:  # (paused meanwhile: nothing is placed again, nothing to say)
            off.update(since_ms=0, upto_ms=now_ms)
        elif self.blocked() or not self.account_at:
            return  # (stopping: the next controller's to tell; or for a moment — the account signed in again, its orders not read yet: said after it)
        elif self.notify(self.taken_off_text([pair for at, pair in self.taken.values() if at > off["upto_ms"]]), key="preopen:taken-off"):
            off.update(since_ms=0, upto_ms=now_ms, said_ms=now_ms)
        else:
            off.update(since_ms=now_ms, last_ms=now_ms)  # (no chat took it: once more a while on)
            return
        self.taken = {oid: x for oid, x in self.taken.items() if now_ms - x[0] < core.DAY_MS}
        self.keep_times(TAKEN_OFF_KEY, {k: off[k] for k in ("said_ms", "upto_ms")})

    def taken_fate(self, pair: dict, strikes: dict[str, int], quoted: set[tuple[str, int]]) -> str:
        """What becomes of a level somebody else withdrew an order of: "back" (placed again since), "soon" (it will be: supersedable's
        rules, once its last reads are in), else why it is not (TAKEN_OFF_GONE). ``quoted``: the rounds the settings quote now."""
        key, card, start = record_key(pair), str(pair.get("key") or ""), int(pair["start_ms"])
        if has_fill(pair):
            return "filled"
        price = whole_quote(pair)[0]  # (1.155.56: by its level's price — another level may stand on that key since the ladder changed)
        if any(p is not pair and (p["phase"] == "active" or has_fill(p)) and whole_quote(p)[0] == price for p in self.ledger.window_rows(window_of(pair))):
            return "back"  # (one filled by now as well: a price with a fill is not quoted again, so it came after)
        if core.protocol_refusal(window_of(pair)) and not self.settings.predict_protocol:
            return "protocol"
        if self.card_stopped(card, start):
            return "stopped"
        if self.watch_stops(card, start):
            return "watched"  # 1.155.60
        if self.frozen and self.frozen_window(window_of(pair)):
            return "kept"
        if (half := self.half_of(card, start)) is not None and int(pair.get("level") or 0) not in half:
            return "stopped"
        unread = 0 if pair.get("accounted") else 1
        if start - self.now() < self.settings.timing(card).entry_cutoff * 1000 + unread * LATE_FILL_MS:
            return "late"
        if (card, start) not in quoted or all(float(p) != price for p, _ in self.settings.levels_for(card)):
            return "off"
        return "spent" if strikes.get(key, 0) + unread >= MAX_ATTEMPTS else "soon"

    TAKEN_OFF_GONE = {"filled": "所在的场次已经有成交", "late": "快开场了", "spent": f"同一档已经试满 {MAX_ATTEMPTS} 次", "off": "按现在的设置不挂",
                      "protocol": "场次改走了 Predict 的新协议", "stopped": "那张卡今天到了自己的止损线", "kept": "所在的场次还留着按旧设置挂的单",
                      "watched": "BTC 5 分钟因为盯的地址出现停着"}

    def taken_off_text(self, pairs: list[dict]) -> str:
        """The notice's words for these orders (each by its record): how many of them are placed again, and why the others are not. It promised
        all of them (an independent read of 1.155.51): a round with its other side filled is never quoted again, that fill left unhedged."""
        strikes = self.ledger.strikes()
        quoted = {(rolling.key, start) for rolling, start in window_starts(self.now(), self.owner.config, self.settings, self.windows_kept)}
        fates = collections.Counter(self.taken_fate(pair, strikes, quoted) for pair in pairs)
        n, back, soon, more = len(pairs), fates["back"], fates["soon"], self.taken_off_unread()
        why = [(words, fates[fate]) for fate, words in self.TAKEN_OFF_GONE.items() if fates[fate]]
        text = (f"ℹ️ 有 {n:,} 张预挂单被撤掉了，不是机器人撤的，多半是" + ("因为场次改走了 Predict 的新协议。" if fates["protocol"] == n else "你在 Predict 网站上撤的。")
                + (f"另外 {more:,} 张也不在挂单列表里了，正在逐张核对。" if more else "") + "预挂还开着")
        if soon == n:
            text += "，核对完的会按设置陆续重新挂上（有成交的、快开场的场次不再挂）。" if more else "，几分钟内会按设置重新挂上。"
        else:
            text += "：" + "；".join(([f"{back:,} 张已经按设置重新挂上了"] if back else []) + ([f"{soon:,} 张几分钟内会按设置重新挂上"] if soon else [])
                                    + ([f"{n - back - soon:,} 张不再挂（" + ("、".join(f"{words} {k:,} 张" for words, k in why) if len(why) > 1 else why[0][0]) + "）"] if why else [])
                                    + (["正在核对的，能挂的会陆续重新挂上"] if more else [])) + "。"
        if (soon or more) and (short := self.budget_problem()):
            text += f"不过现在还挂不了：{short}，解决了才会挂。"
        return text + ("\n不想让它再挂：发 /preopen pause（还挂着的也一起撤掉，恢复发 /preopen resume），或者在控制台关掉“开盘前预挂”" if back or soon or more else "")

    def taken_off_line(self) -> str:
        """...and the status's line of them, for a day."""
        now = self.now()
        if not (day := [at for at, _ in self.taken.values() if now - at < core.DAY_MS]):
            return ""
        return (f"\n不是机器人撤的预挂单：近 24 小时 {len(day):,} 张（最近一次 {day_hms(max(day), now)}，多半是在 Predict 网站上撤的）"
                + ("" if self.blocked() or self.winding else "；预挂开着，撤掉的会按设置重新挂（有成交的、快开场的场次除外），不想再挂就发 /preopen pause"))

    def parked_rounds(self) -> list[tuple[str, int, dict]]:
        """The rounds set aside for a while, each once — by its level that waits the shortest: (key, until when, the candidate)."""
        first: dict[str, tuple[str, int, dict]] = {}
        for key, (at, c) in sorted(self.parked.items(), key=lambda kv: kv[1][0]):
            first.setdefault(key.split("@")[0].split("#")[0], (key, at, c))
        return list(first.values())

    def queued_keys(self) -> list[str]:
        """The keys of the candidates queued to be placed now (the ones set aside for a while are ``parked``'s)."""
        return [key for _, key, _ in self.queue._queue]

    def check(self) -> str:
        """/preopen check: what is wrong now, in one message — the cooldown and the 429s, the account snapshot, why nothing
        new is placed, the stock cards held, the cards their own loss line stopped today (1.155.24), the candidates waiting, the
        pairs not cleared long after their cancel time, the orders in doubt, the last problems."""
        now = self.now()
        hms = lambda ms: day_hms(ms, now)
        hold = (self.hold() or self.budget_problem()) if self.alive else ""
        cooldown = self.cooldown()
        limited = [t for t in self.limited_at if now - t <= core.DAY_MS]
        stuck = self.stuck_pairs(now)
        unknown = [(p, s) for p in self.ledger.rows.values() if not p.get("accounted") for s, o in p["orders"].items() if o["state"] == "unknown"]
        recent = [(t, e) for t, e in self.errors if now - t <= 600_000]
        card_line = self.card_loss_text().strip()  # 1.155.24: the cards' own loss lines — a card stopped today is a thing to see here
        watch_line = self.watch.line().strip()  # 1.155.60: 指定地址出现就停 — stopped by it, or not able to watch, is a thing to see here
        problems = bool(cooldown or hold or self.card_holds or self.cards_stopped() or self.cards_halved() or stuck or unknown or recent or not self.alive
                        or self.watch.hit is not None and watch_line or watch_line and self.watch.trouble())
        lines = [f"开盘前预挂体检 {hms(now)}：{'有问题' if problems else '正常'}" + ("" if self.alive else f"；本模式已停止：{self.error}")]
        lines.append(f"限流：{cooldown or '没有冷却'}；24 小时内触发 {len(limited)} 次" + (f"，最近 {hms(limited[-1])}" if limited else ""))
        lines.append(f"账户快照：{'还没读到' if not self.account_at else str((now - self.account_at) // 1000) + ' 秒前'}；余额 {self.balance:.2f}U，"
                     f"账户挂单占用 {self.open_reserved:.2f}U，本模式预留 {self.risk():.2f}U（{f'限额 {self.settings.max_open_usd:.12g}U' if self.settings.max_open_usd else '不设上限'}）"
                     + (f"；另有 {self.unmanaged} 笔两个策略都没记录的挂单：" + "；".join(self.unmanaged_detail) + ("…" if self.unmanaged > len(self.unmanaged_detail) else "")
                        if self.unmanaged else ""))
        lines.append(f"新挂：{hold or '正常'}；队列 {rounds_text(self.queued_keys())}，等候 {rounds_text(self.parked)}"
                     + ("：" + "；".join(f"{c.get('name') or slug} 等到 {hms(at)}" for slug, at, c in self.parked_rounds()[:5]) if self.parked else ""))
        if self.card_holds:
            lines.append("股票卡暂停：" + "；".join(self.card_holds.values()))
        if unguarded := self.unguarded_text():
            lines.append(unguarded)
        if card_line:
            lines.append(card_line)
        if watch_line:
            lines.append(watch_line)
        lines.append(f"撤单后超过 {STUCK_MS // 60_000} 分钟未结清：{rounds_text(map(record_key, stuck))}"
                     + ("：" + "；".join(f"{p.get('name') or p['slug']}（{'/'.join(o['state'] for o in p['orders'].values())}，{p.get('reason') or '?'}）" for p in one_a_round(stuck)[:5]) if stuck else ""))
        waiting = one_a_round(whole := self.settle_waiting(now))
        if waiting:  # 1.154.81: filled, read final, Predict not done with the market yet — no problem till SETTLE_WAIT_MAX_MS past the end
            lines.append(f"等 Predict 结算（有成交、两边已读完，等 Predict 把市场写成已结算；超过结束后 {SETTLE_WAIT_MAX_MS // 3600_000} 小时才算有问题）：{rounds_text(map(record_key, whole))}："
                         + "；".join(settle_wait_text(p, now) for p in waiting[:5]) + ("…" if len(waiting) > 5 else ""))
        if refusal := self.refusal_line():
            lines.append(refusal)
        lines.append(f"状态未知的订单：{len(unknown)} 张" + ("：" + "；".join(f"{p.get('name') or p['slug']} 买{SIDE_WORDS.get(s, s)} {core.cents(float(p.get('price') or 0))}" for p, s in unknown[:5]) if unknown else ""))
        lines.append(self.bulk_line())
        lines.append("最近 10 分钟的问题：" + ("；".join(f"{hms(t)} {e}" for t, e in recent[-5:]) if recent else "无"))
        return "\n".join(lines)

    def stopped(self) -> bool:
        return self.owner.stopping.is_set() or self.stop.is_set()

    def withdrawing(self) -> str:
        """An operator's stop, which withdraws the resting pairs: the mode switched off (winding down, 1.141.0) or paused, real
        trading off, paused or killed, the day's loss cap reached, this mode's own loss line reached (1.155.12, loss_stop).
        Not the process or the mode stopping (on_stop decides
        what stays on the book), and not the account not verified yet at a start (1.128.3: that withdrew every pair just
        taken over, and re-quoted them)."""
        c = self.owner.config
        if self.winding:
            return self.winding
        if self.manual_pause:
            return "本模式已手动暂停（/preopen resume 恢复）"
        if c.live_mode != "on" or not c.live_allowed:
            return getattr(c, "safe_head", "") or "真实交易未开启"  # (1.155.44: the safe mode names itself)
        if reason := self.owner.live_paused() or self.owner.live_killed():
            return reason
        cap, line = c.live_max_daily_loss_usd, self.loss_line()
        mine = self.daily_pnl() if cap or line else 0.0  # (summed once for both: it walks the day's records)
        if cap and mine + self.owner.live_daily_pnl(self.owner.sim_trades(), self.now()) + float(getattr(self.owner, "rules_pnl", lambda: 0.0)()) <= -cap:  # the rule taker's day too (1.153.0)
            return "已达到今日真实亏损上限"
        return self.loss_stop(mine) if line else ""  # 1.155.12: this mode's own loss line (PREOPEN_MAX_DAILY_LOSS_USD)

    def blocked(self) -> str:
        """Why nothing new goes out: stopping, an operator's stop (withdrawing), the bot's token asked about again (1.155.44,
        LiveBot.telegram_doubt: seconds, at a start — what rests is withdrawn at its time meanwhile), or the account not verified yet."""
        if self.stopped():
            return "进程或预挂模式停止中"
        if why := self.withdrawing() or getattr(self.owner, "telegram_doubted", ""):
            return why
        return "账户未就绪" if not self.owner.live.ready else ""

    # --- 1.155.12: this mode's own loss line (PREOPEN_MAX_DAILY_LOSS_USD; the owner: "预挂的加个止损线") ----------------------------
    def loss_line(self) -> float:
        """PREOPEN_MAX_DAILY_LOSS_USD: this mode's own loss line, 0 = none. A top-level setting read at use: saving it on the control
        page restarts no controller (LiveBot.preopen_apply restarts one on any change of PreopenSettings) — raised or set to 0,
        it lifts the stop at the cancellation loop's next pass (check_loss_stop)."""
        return float(getattr(self.owner.config, "preopen_max_daily_loss_usd", 0) or 0)

    def beijing_day(self) -> str:
        return dt.datetime.fromtimestamp(self.now() / 1000, core.BEIJING).date().isoformat()  # (daily_pnl's day)

    def loss_today(self) -> dict | None:
        """Today's trip of the loss line (Beijing day) as check_loss_stop kept it; None for none — never tripped, lifted, or an
        earlier day's (the day's end lifts it: today's P&L starts again at nothing)."""
        rec = self.loss_rec
        return rec if rec and rec.get("day") == self.beijing_day() else None

    def loss_stop(self, pnl: float | None = None) -> str:
        """Why this mode is stopped by its own loss line, "" when it is not. Today's settled P&L of this mode alone (daily_pnl;
        ``pnl`` when the caller has summed it) at or under −line stops it: withdrawing says so, so every resting pair is withdrawn
        (due — a free withdrawal, quoted again once the stop lifts) and nothing new goes out. The model trader and the rule taker
        are not stopped by it: the day's stop of all three together (LIVE_MAX_DAILY_LOSS_USD) is apart and as before.

        Once tripped it holds for the rest of the Beijing day — a later win taking the figure back over the line, a restart, the
        page's 恢复 or /live resume do not lift it (check_loss_stop keeps the trip in the ledger). The line raised past both the
        one it tripped at and the day's loss, or set to 0, lifts it at once: the owner's way back the same day ("触及到止损 想手动
        恢复 直接修改止损金额会恢复吗" — for the day's stop of all three it took the resume as well). A line lowered under the trip's
        keeps it stopped."""
        line = self.loss_line()
        if not line:
            return ""
        pnl = self.daily_pnl() if pnl is None else pnl
        rec = self.loss_today()
        tripped = float(rec.get("line") or 0) if rec else 0.0
        if pnl > -line and line > tripped:
            return ""
        import live
        how = f"把“预挂当日止损线”改到大于 {usd_short(max(tripped, -pnl))} 或改成 0 就恢复，不改的话北京时间 0 点自动恢复"
        if pnl > -line:  # tripped earlier today, the day back over the line since: held all the same
            at = dt.datetime.fromtimestamp(int(rec.get("at") or 0) / 1000, core.BEIJING).strftime("%H:%M")
            return (f"预挂止损：今天 {at} 预挂已结算亏到 {live.money(float(rec.get('pnl') or 0))}，到了预挂当日止损线 {usd_short(tripped)}，"
                    f"今天不再挂（现在 {live.money(pnl)}）；{how}")
        return f"预挂止损：预挂今日已结算 {live.money(pnl)}，到了预挂当日止损线 {usd_short(line)}，今天不再挂；{how}"

    def check_loss_stop(self, now: int) -> None:
        """The loss line's trip kept and its lift done — each told to the owner — from the cancellation loop, twice a second
        (loss_stop judges by the kept trip meanwhile). Tripped — the day at or under −line, and no trip kept today at this line or
        a higher one: kept with the line, the day's figure and the time (keep_loss). A trip kept today and the line now 0, or
        raised past the line it tripped at with the day above the new one: lifted. An earlier day's is no longer today's."""
        rec, line = self.loss_today(), self.loss_line()
        if rec is None and not line:
            return
        pnl = self.daily_pnl()
        import live
        if rec is not None and (not line or (line > float(rec.get("line") or 0) and pnl > -line)):
            self.keep_loss({})
            self.notify("▶️ 开盘前预挂：预挂止损已解除——" + ("预挂当日止损线改成了 0（不设）" if not line else f"预挂当日止损线改成了 {usd_short(line)}")
                        + f"，今天预挂已结算 {live.money(pnl)}；恢复挂单，撤掉的场次还没到“距开场不足几秒不再新挂”的会重新挂"
                        + (f"。预挂今天再亏到 {live.money(-line)} 会再停" if line else ""), key=f"preopen:loss:lift:{now}")
            rec = None
        if line and pnl <= -line and (rec is None or line > float(rec.get("line") or 0)):
            self.keep_loss({"day": self.beijing_day(), "line": line, "pnl": round(pnl, 6), "at": now})
            self.notify(f"🛑 开盘前预挂：预挂今日已结算 {live.money(pnl)}，到了预挂当日止损线 {usd_short(line)}——预挂的挂单全部撤掉、今天不再挂"
                        "（撤单以 Predict 的确认为准；已成交的等结果照常结算）。原策略和规则吃单照常。"
                        f"想今天恢复：把控制台“预挂当日止损线”改到大于 {usd_short(-pnl)}（今天预挂已亏的数）或改成 0，保存后马上恢复；"
                        "不改的话北京时间 0 点自动恢复（点“恢复”或 /live resume 不解除它）。", key=f"preopen:loss:stop:{now}")

    def keep_loss(self, rec: dict) -> None:
        """The loss line's trip as it now stands ({} = none), in memory and in the ledger's settings (Ledger.kept): a restart
        finds it. A write that fails (a full disk) is said; this run holds the stop by the copy in memory all the same, and it is
        written once the file takes a write (1.155.43: Ledger.put — a mode started again by itself finds it as well)."""
        self.loss_rec = dict(rec)
        try:
            self.ledger.put(LOSS_STOP_KEY, self.loss_rec)
        except Exception as error:
            self.wrote(error, f"预挂止损的记录没写进记录文件（这次运行照样按它停）：{core.clean_error(error) or type(error).__name__}")

    def loss_text(self) -> str:
        """/preopen's line of the day's loss stops (1.155.12): this mode's settled P&L today against its own line, and the day's
        stop of all three (LIVE_MAX_DAILY_LOSS_USD) it is counted in."""
        import live
        line, cap, pnl = self.loss_line(), float(getattr(self.owner.config, "live_max_daily_loss_usd", 0) or 0), self.daily_pnl()
        own = ((f"预挂当日止损线 {usd_short(line)}" + ("（已触发：今天不再挂）" if self.loss_stop(pnl) else f"（预挂再亏 ${pnl + line:,.2f} 就停预挂）"))
               if line else "没设预挂当日止损线（控制台预挂一组“预挂当日止损线”）")
        day = dt.datetime.fromtimestamp(self.now() / 1000, core.BEIJING).date().isoformat()
        rebate = self.ledger.day_rebate(day)  # 1.155.20: beside the P&L, not in it — the stop is the trades' own loss
        return (f"\n止损：预挂今日已结算 {live.money(pnl)}" + (f"（另有挂单返佣预估 +${rebate:,.2f}）" if rebate >= 0.005 else "") + f"；{own}；"
                + (f"总停机线 {usd_short(cap)}（风控里的“当日已结算亏损停机线”，原策略＋预挂＋规则吃单合计）" if cap else "总停机线不设"))

    # --- 1.155.24: each card's own loss line (the owner: "这些没单独设置的市场 加个各个市场的止损，防止被操控") ---------------------
    def card_lines(self) -> tuple[float, dict[str, float]]:
        """(PREOPEN_CARD_MAX_DAILY_LOSS_USD: the line each card has, 0 = none; the cards with a line of their own:
        PREOPEN_<card>_MAX_DAILY_LOSS_USD — Config.preopen_card_loss_lines; 1.155.25: any card's, picked for settings of its own or
        not, and 0.0 there = off, that card stopped by no line). Top-level settings read at use, as loss_line: saving one restarts no
        controller and counts from the cancellation loop's next pass."""
        c = self.owner.config
        return float(getattr(c, "preopen_card_max_daily_loss_usd", 0) or 0), dict(getattr(c, "preopen_card_loss_lines", ()) or ())

    def mark_card_stops(self) -> None:
        """card_stop_until anew from the kept trips: for each stopped card, the end of the Beijing day its line tripped on. 1.155.54:
        a card whose trip says ``half`` is not stopped — card_half, till that same end."""
        ends = {key: day_end_ms(str(rec.get("day") or "")) for key, rec in self.card_stops.items()}
        self.card_stop_until = {key: end for key, end in ends.items() if not self.card_stops[key].get("half")}
        self.card_half = {key: (end, self.half_levels(key), int(self.card_stops[key].get("since") or self.card_stops[key].get("at") or 0))
                          for key, end in ends.items() if self.card_stops[key].get("half")}
        self.half_windows = {}

    # 1.155.54 (the owner, 12-30: "我宁愿把每次的仓位降低一半，长期持续运行，也不愿意每天因为亏损达到某个金额就停止交易"; asked how, he chose
    # "到线后减半继续", card by card): a card of PREOPEN_HALVE_MARKETS is not stopped at its line — its rounds of the rest of the Beijing day go
    # on with about half their shares (half_ladder), tomorrow's as ever. The same trip, kept and lifted as a stop is; none picked: as before.
    #
    # The records say what the halving did (note_halved, enqueue): a level it withdrew (``halved``), one quoted at half its shares (``half``: the
    # whole of them), one quoted while its card was on half (``trip``: since when that was). So a restart or a level changed since halves
    # nothing twice — a round resting as placed under another ladder (PREOPEN_KEEP_PLACED) included: halved by its own, once, and its own
    # comes back (own_left) — and once the card is off half, one quoted at half its shares makes room for the whole (half_over)
    def halved_cards(self) -> frozenset:
        """PREOPEN_HALVE_MARKETS: the cards that go on with half their size at their own daily loss line, instead of stopping. Read at use,
        as the lines are (card_lines)."""
        return frozenset(getattr(self.owner.config, "preopen_card_halves", ()) or ())

    def half_levels(self, key: str) -> dict[int, tuple[D, D]]:
        """What a round of the card keeps of its levels on half its size (half_ladder) — as it was as the card came to its line, where its
        ladder has been changed since (the trip's ``keep``: keep_card_stops)."""
        keep = (self.card_stops.get(key) or {}).get("keep")
        return half_ladder(dict(enumerate(self.settings.levels_for(key))), None if keep is None else [(D(str(price)), D(str(shares))) for price, shares in keep])

    def half_of(self, key: str, start_ms: int) -> dict[int, tuple[D, D]] | None:
        """What a round of the card keeps of its levels while the card is on half its size (half_ladder); None when it is not, or the
        round starts after that Beijing day: quoted as ever."""
        until, half, _ = self.card_half.get(key, (0, None, 0))
        return half if start_ms < until else None

    def levels_now(self, key: str, start_ms: int) -> dict[int, tuple[D, D]]:
        """The levels a round of the card is quoted at now, {level: (price, shares)}: the settings' (levels_for); none while its card's own
        loss line stops it (card_stopped), or (1.155.60) a watched address's stop holds the round (watch_stops); half of them while the card goes on
        with half its size (half_of)."""
        if self.card_stopped(key, start_ms) or self.watch_stops(key, start_ms):
            return {}
        half = self.half_of(key, start_ms)
        return dict(enumerate(self.settings.levels_for(key))) if half is None else half

    def round_levels(self, window: str, key: str, start_ms: int) -> dict[int, tuple[D, D]]:
        """The levels a round is to be quoted at now: its card's (levels_now) — or, for one resting as placed under another ladder
        (PREOPEN_KEEP_PLACED: frozen_window), what the halving took of its own (own_left) and nothing else."""
        if self.card_stopped(key, start_ms) or self.watch_stops(key, start_ms):
            return {}
        return self.own_left(window)[1] if self.frozen and self.frozen_window(window) else self.levels_now(key, start_ms)

    def levels_due(self, window: str, key: str, start_ms: int, now: int) -> dict[int, tuple[D, D]]:
        """...those due by ``now``: the first of them, which keeps its queue position, and with the round within PREOPEN_DEEP_AHEAD_MINUTES of its
        start the deeper ones. 1.155.57 (an outside audit, 12-30: P2-03): the first that is quoted. A level put in on top while the card is on
        half its size leaves that half to the levels below (half_ladder: ``stay``) — by their places all of them deep ones, and a round farther off
        rested with no order at all. In a round as placed under another ladder what comes back (own_left) goes by its place, as ever."""
        levels = self.round_levels(window, key, start_ms)
        if start_ms - now <= self.settings.deep_ahead_minutes * 60_000:
            return levels
        first = 0 if self.frozen and self.frozen_window(window) else min(levels, default=0)
        return {level: quote for level, quote in levels.items() if level <= first}

    def own_left(self, window: str) -> tuple[bool, dict[int, tuple[D, D]]]:
        """Of a round the halving has been at while it rested as placed under another ladder (``halved``'s ``own``): whether it is still that
        ladder's, and the levels of it to be quoted now — those the halving withdrew, at half their shares while the card is on half (those with
        a ``back``), whole once it no longer is. It is while a pair of before the halving stands (resting, filled, or its withdrawal not
        read to its end), or one quoted by that ladder since (``own``); or, nothing standing, while all it had was taken by the halving and
        comes back. Whatever else withdrew its pairs — a pause, a change of the settings — makes it the settings', as ever. By the price: a level
        put in or taken out since has moved the places (relevel); one whose place is held now takes the next free one."""
        rows = self.ledger.window_rows(window)
        last: dict[float, dict] = {}
        for p in rows:
            price = pair_quote(p)[0]
            if price not in last or int(p.get("created_ms") or 0) >= int(last[price].get("created_ms") or 0):
                last[price] = p
        stands = lambda p: p["phase"] == "active" or not p.get("accounted")
        taken = [p for p in last.values() if p.get("halved") and p["phase"] != "active"]
        since = max((int(p["halved"].get("ms") or 0) for p in rows if (p.get("halved") or {}).get("own")), default=0)
        left = any(stands(p) and (p.get("own") or int(p.get("created_ms") or 0) <= since) for p in rows)
        others = [p for p in last.values() if p["phase"] != "active" and not p.get("halved") and not has_fill(p)]
        if any(not p.get("accounted") for p in others) or others and not any(p["phase"] == "active" for p in last.values()):
            return left, {}
        back = {id(p) for p in taken}
        held = {int(p.get("level") or 0) for p in rows if "@" not in str(p.get("slug") or "") and (stands(p) or has_fill(p)) and id(p) not in back}
        out: dict[int, tuple[D, D]] = {}
        for p in sorted(taken, key=lambda p: -pair_quote(p)[0]):
            on_half = self.half_of(str(p.get("key") or ""), int(p.get("start_ms") or 0)) is not None
            shares = D(str(p["halved"].get("back") or 0)) if on_half else D(f"{whole_quote(p)[1]:.12g}")
            if shares > 0:
                own = int(p.get("level") or 0)
                level = own if own not in held else next((i for i in range(1, core.PREOPEN_MAX_LEVELS) if i not in held), None)
                if level is not None:
                    held.add(level)
                    out[level] = (D(str(p["price"])), shares)
        return left or bool(since and out), dict(sorted(out.items()))

    def half_window(self, window: str) -> dict[float, D]:
        """The half of such a round's own levels, {price: shares}: of those resting, filled, on their way off the book, or taken by the
        halving, at their whole shares. One with levels quoted while its card was on half (``trip``), whole ones, and none on its card's whole
        size since, is at its half already — whatever else its ladder had, nobody knows any more: all it has but what the halving took."""
        if window not in self.half_windows:
            rows = [p for p in self.ledger.window_rows(window) if p["phase"] == "active" or not p.get("accounted") or p.get("halved") or has_fill(p)]
            on = max((int(p.get("trip") or 0) for p in rows), default=0)
            whole = any(p.get("half") or not p.get("trip") and int(p.get("created_ms") or 0) > on for p in rows)
            own: dict[float, float] = {}
            for p in rows:
                if whole or not p.get("halved"):
                    price, shares = whole_quote(p)
                    own[price] = max(own.get(price, 0.0), shares)
            levels = {i: (D(f"{price:.12g}"), D(f"{shares:.12g}")) for i, (price, shares) in enumerate(sorted(own.items(), reverse=True))}
            self.half_windows[window] = {float(price): shares for price, shares in (half_ladder(levels) if whole else levels).values()}
        return self.half_windows[window]

    def whole_shares(self, window: str, key: str, level: int, price: D, shares: D) -> D:
        """The shares of a level on its card's whole size, for one to be quoted at ``shares``: the settings' — or, in a round as placed under
        another ladder, those it was placed with there."""
        if self.frozen and self.frozen_window(window):
            return max([shares, *(D(f"{whole_quote(p)[1]:.12g}") for p in self.ledger.window_rows(window) if whole_quote(p)[0] == float(price))])
        ladder = self.settings.levels_for(key)
        return max(shares, ladder[level][1]) if level < len(ladder) and ladder[level][0] == price else shares

    def half_here(self, pair: dict, half: Mapping[int, tuple]) -> D:
        """The shares a pair's level keeps on half its card's size (0: it goes): of ``half``, the card's — or of the round's own ladder."""
        if self.frozen and self.frozen_window(window := window_of(pair)):
            return self.half_window(window).get(pair_quote(pair)[0], D(0))
        return half.get(int(pair.get("level") or 0), (D(0), D(0)))[1]

    def time_again(self, pair: dict) -> bool:
        """Whether a pair withdrawn now can be quoted again before the entry cut-off (HALF_AGAIN_MS)."""
        return int(pair.get("start_ms") or 0) - self.now() >= self.settings.timing(str(pair.get("key") or "")).entry_cutoff * 1000 + HALF_AGAIN_MS

    def over_half(self, pair: dict, resting: bool = True) -> bool:
        """Whether a pair (or a candidate for one) is past the half its card goes on with (half_of): withdrawn, or not sent. Never one with
        a fill: its other side, once filled, makes the round whole — withdrawn, the fill would stand alone. Nor one quoted on half already
        (``half``). A level to be quoted again at half its shares: one ``resting`` with no time for that (time_again) stays as it is."""
        half = self.half_of(str(pair.get("key") or ""), int(pair.get("start_ms") or 0))
        if half is None or pair.get("half") or has_fill(pair):
            return False
        keep = self.half_here(pair, half)
        return pair_quote(pair)[1] > float(keep) + 1e-9 and (not keep or not resting or self.time_again(pair))

    def to_halve(self, pair: dict) -> bool:
        """Whether a resting pair is withdrawn now for its card's half: past it — and its round, where that rests as placed under another
        ladder, not halved since the card went on half (halved_rounds). 1.155.57 (an outside audit, 12-30: P1-06): that mark is read off the
        records at a start (halved_before), whatever ladder the round goes by: one of the settings' own, its levels changed on the control page
        since with PREOPEN_KEEP_PLACED on, kept shares of before the change that its new half has not."""
        until, _, since = self.card_half.get(str(pair.get("key") or ""), (0, None, 0))
        if int(pair["start_ms"]) >= until or self.halved_rounds.get(window := window_of(pair)) == since and self.frozen and self.frozen_window(window):
            return False
        return self.over_half(pair)

    def half_over(self, pair: dict) -> bool:
        """Whether a pair (or a candidate for one) quoted at half its level's shares is to make room for the whole: its card is on half no
        longer — the line raised, or taken off (check_card_stops) — it has no fill, and there is time to quote it again (time_again)."""
        price, whole = whole_quote(pair)
        return (whole > pair_quote(pair)[1] + 1e-9 and self.half_of(str(pair.get("key") or ""), int(pair.get("start_ms") or 0)) is None
                and not has_fill(pair) and self.time_again(pair))

    def note_halved(self, pairs: list[dict]) -> None:
        """The pairs the halving is about to withdraw say so on their records (``halved``, written with the withdrawal: cancel_many,
        cancel_pair): since when their card is on half (``since``: 0 for one making room for the whole once that is over), when it was (``ms``),
        the shares the level comes back at while the card is on half (``back``: "0" for none), and whether its round was resting as placed
        under another ladder (``own``: own_left) — that round has been halved with it. Not a stopped card's pairs."""
        now = self.now()
        for pair in pairs:
            key, start, window = str(pair.get("key") or ""), int(pair.get("start_ms") or 0), window_of(pair)
            if self.card_stopped(key, start) or self.watch_stops(key, start):  # (1.155.60: nor one a watched address's stop withdraws)
                continue
            half, since, back = self.half_of(key, start), 0, D(f"{pair_quote(pair)[1]:.12g}")
            own = bool(self.frozen) and self.frozen_window(window)
            if half is not None:
                since, back = self.card_half[key][2], self.half_here(pair, half)
            pair["halved"] = {"since": since, "ms": now, "back": f"{back:f}", **({"own": True} if own else {})}
            if own and since:
                self.halved_rounds[window] = since

    def half_sizes(self, key: str) -> tuple[float, float]:
        """The shares a side of a card's rounds: as ever, and on half its size."""
        whole, half = self.settings.levels_for(key), self.half_levels(key).values()
        return tuple(float(sum((D(str(shares)) for _, shares in ladder), D(0))) for ladder in (whole, half))

    def half_words(self, key: str, stopped: bool = False) -> str:
        """What a card on half its size goes on with, as its notice says it: the shares a side before and after, which levels stay — or, of a
        card ``stopped`` until now, are quoted again — with the whole mode held (withdrawing: its own loss line, the day's stop, a pause), what
        it goes on with once that is over."""
        (was, now), whole, half, held = self.half_sizes(key), self.settings.levels_for(key), self.half_levels(key), bool(self.withdrawing())
        if now >= was:
            return (f"它每档已经是 Predict 收的最小份数（每边 {was:,.12g} 份），没法再减，今天照原样挂"
                    + ("——不过预挂现在整个停着，恢复以后才挂" if held else ""))
        words = f"它今天剩下的场次，每边从 {was:,.12g} 份减到 {now:,.12g} 份："
        if held:
            words = f"不单独停它；不过预挂现在整个停着，什么都不挂，恢复以后，{words}按 {ladder_words(half)} 挂"
        elif len(half) < len(whole) and stopped:
            words += f"只挂 {ladder_words(half)}（已经撤掉的重新挂、重新排队，还没撤的不动；已有成交的档不动）"
        elif len(half) < len(whole):
            words += f"留 {ladder_words(half)}，另外 {len(whole) - len(half)} 档撤掉（留下的单不动，排队位置还在；已有成交的档不动）"
        else:
            words += f"撤掉后按 {ladder_words(half)} 重新挂（{self.again_words(key)}）"
        if not held and (n := len(self.own_rounds(key))):  # (PREOPEN_KEEP_PLACED: rounds as placed under another ladder)
            words += f"。其中 {n} 场是按旧设置挂的，照它们自己的档位减半"
        return words + "。明天（北京时间 0 点以后）开场的场次照原份数"

    def again_words(self, key: str) -> str:
        """What comes with a level withdrawn to be quoted again at another size (time_again)."""
        near = math.ceil((self.settings.timing(key).entry_cutoff * 1000 + HALF_AGAIN_MS) / 60_000)
        return f"要两三分钟，重新排队；{near} 分钟内开场的、已有成交的不动"

    def own_rounds(self, key: str) -> list[str]:
        """The card's rounds of today still ahead that rest as placed under another ladder (frozen_window)."""
        until, now = self.card_half.get(key, (0, None, 0))[0] or day_end_ms(self.beijing_day()), self.now()
        return [window for window in list(self.frozen) if any(p.get("key") == key and now < int(p.get("start_ms") or 0) < until for p in self.ledger.window_rows(window)[:1])
                and self.frozen_window(window)]

    def card_stopped(self, key: str, start_ms: int) -> bool:
        """Whether a window is not quoted for its card's own loss line: the card tripped it (check_card_stops) and the window starts
        before the end of that Beijing day. A window of the next day is quoted, and one resting stays: that day's P&L starts again
        at nothing, and a day's quotes with their places in the queue are not thrown away for today's stop."""
        return start_ms < self.card_stop_until.get(key, 0)

    def card_stop_text(self, key: str) -> str:
        """Why a window of a stopped card is not sent (before_send). 1.155.54: or a level of one that goes on with half its size."""
        line = float((self.card_stops.get(key) or {}).get("line") or 0)
        return f"{card_name(key)}今天亏到了这张卡的当日止损线 {usd_short(line)}，今天" + ("减半挂：这一单超出一半的份数" if key in self.card_half else "不再挂这张卡")

    def line_holds(self, pair: dict, resting: bool = False) -> str:
        """Why a pair of a card at its own daily loss line is not sent, or withdrawn as soon as it is (``resting``): the card stopped, or
        (1.155.54) on half its size and this pair past that half — or no longer, and this pair at half its level's shares; "" for any other."""
        key = str(pair.get("key") or "")
        if self.card_stopped(key, int(pair.get("start_ms") or 0)) or self.over_half(pair, resting):
            return self.card_stop_text(key)
        # 1.155.60: ...or a watched address's stop holds its round (watch_stops) — but for one resting with a side filled whole: its other side
        # is that fill's (whole_side_filled: check_watch leaves it too)
        if self.watch_stops(key, int(pair.get("start_ms") or 0)) and not (resting and (whole_side_filled(pair) or self.watch.took_whole(pair))):
            return self.watch.stop_words()
        return f"{card_name(key)}今天的减半已解除：这一档按原来的份数重新挂" if pair.get("half") and self.half_over(pair) else ""

    def watch_stops(self, key: str, start_ms: int) -> bool:
        """1.155.60: whether a round is not quoted because a watched address showed up (Watch.hit): its card the watched one, that stop in force,
        the round within PREOPEN_BTC5_WATCH_MINUTES of its start — or no later than the farthest one the address took in (Watch.far_ms). A later
        round is quoted and rests on, till it comes that near."""
        watch = getattr(self, "watch", None)
        if watch is None or watch.hit is None or key != core.PREOPEN_WATCH_CARD or not watch.on():  # (Watch.holding)
            return False
        return start_ms - self.now() <= watch.near_ms() or start_ms <= watch.far_ms()

    def watch_armed(self, now: int, starts: Iterable[int]) -> bool:
        """Whether a take by a watched address is one to stop the card for: an order of the card's rests, or is on its way to the book, in a
        round that starts within the minutes set (WATCH_ARM_MIN_MS at the least: with a minute set the next round is four away most of the
        time) or in a round it took in (``starts``). On its way: queued, being placed, or withdrawn and about to be quoted again — a stop
        just lifted, a pause just over: its rounds come back within a minute, and a take seen meanwhile is the one that would meet them.
        With none — the weekend's pause, the mode paused or at a loss line, the card at its own — the take touches nothing, and a stop
        only the owner lifts would outlast the pause for no reason."""
        rolling = self.watch.card()
        reach = max(self.watch.near_ms(), WATCH_ARM_MIN_MS)
        slugs = {rolling.slug_of(start): start for start in (*range(now - now % rolling.window_ms + rolling.window_ms, now + reach + 1, rolling.window_ms),
                                                             *(s for s in starts if s > now))}
        if any(name.split("@")[0].split("#")[0] in slugs for name in (*self.placing, *self.queued, *self.parked)):  # (a level's name: its round's, '#<level>')
            return True
        idle = bool(self.withdrawing())
        cutoff = int(self.settings.timing(rolling.key).entry_cutoff) * 1000
        for slug, start in slugs.items():
            again = not idle and start - now >= cutoff and not self.card_stopped(rolling.key, start)  # the round is one quoted again
            for p in self.ledger.window_rows(slug):
                if p["phase"] == "active":
                    if now < int(p["cancel_ms"]):
                        return True
                elif again and p.get("free") and (not p.get("accounted") or self.supersedable(p)):
                    return True  # withdrawn through no failure of its own: quoted again once its last read is in (wanted_levels)
        return False

    def watch_starts(self) -> list[int]:
        """The watched card's rounds this mode looks for now, the soonest first (window_starts: the weekend's and the hours switched off
        left out, as far ahead as the card is quoted)."""
        key = core.PREOPEN_WATCH_CARD
        return [start for rolling, start in window_starts(self.now(), self.owner.config, self.settings, self.windows_kept) if rolling.key == key]

    def watch_coming(self, now: int, starts: Iterable[int]) -> bool:
        """1.155.62 (the independent review, 01-02): whether this mode is about to quote a round of the watched card that a take reaches —
        one starting within the minutes set (watch_armed's reach) or one it took in (``starts``) —, a record of it there or not yet: looked
        for now (watch_starts), the entry cut-off or more from its start, not its card's own loss line's, and no operator's stop in
        force (withdrawing). What watch_armed cannot see after a stop that outlasted the rounds quoted when it began: the rounds listed
        meanwhile have no record until the discovery's next pass (Watch.lift_undone)."""
        if self.withdrawing():
            return False
        key, took = core.PREOPEN_WATCH_CARD, set(starts)
        reach = max(self.watch.near_ms(), WATCH_ARM_MIN_MS)
        cutoff = int(self.settings.timing(key).entry_cutoff) * 1000
        return any(start - now >= cutoff and (start - now <= reach or start in took) and not self.card_stopped(key, start) for start in self.watch_starts())

    def watch_client(self, which: str = "v1") -> Any:
        """The client the watch asks on: its own (watch_api; watch_api2 for the new protocol's list), unless the api was put in from outside
        (the tests): then that one."""
        if self.api is not getattr(self, "api_made", None):
            return self.api
        return self.watch_api2 if which == "v2" else self.watch_api

    def watch_pace(self) -> float:
        """The pace, a minute, the watch's polls take their tokens from (Watch.pace_every): the key's order reads' where they have one of
        their own, else its orders' and cancels' (core.predict_pacer_for); 0 where nothing is paced (PREDICT_PACING off) or the api was
        put in from outside (the tests)."""
        if self.api is not getattr(self, "api_made", None) or not core.PREDICT_PACING:
            return 0.0
        return float(core.predict_pacer_for(str(getattr(self.watch_api, "api_key", "") or ""), "GET", "/orders/matches").per_min)

    def watch_cooling(self) -> float:
        """Seconds the mode's key still cools down for a read (≤ 0: it does not): the watch asks nothing meanwhile — its own client shares no
        cooldown, so that a 429 of its own holds nothing of the mode's back."""
        cooling = getattr(self.api, "cooling", None)
        if callable(cooling):
            return float(cooling("GET", "/orders/matches"))
        return float(getattr(self.api, "blocked_until", 0.0) or 0.0) - time.monotonic()

    def check_watch(self, now: int) -> None:
        """1.155.60: while a watched address's stop holds (Watch.hit), BTC 5-minute's resting pairs of the rounds that start within
        PREOPEN_BTC5_WATCH_MINUTES — and of those up to the farthest it took in (Watch.far_ms) — are withdrawn: at the stop itself (Watch.trip) and
        at every turn of the cancellation loop, so that each later round goes as it comes that near — free, beside the loop as a stock card's
        hold's (check_cards), the soonest round first and a stopped
        card's batch at a time (card_stop_batch). Not a pair with a side filled whole (whole_side_filled: what rests of it is that fill's other
        side — nor one the address's own matches say it has just filled so, Watch.took_whole), nor one at its cancel time (the loop's own: due)
        or still being placed (place_pair withdraws that one itself: line_holds). Nothing while the whole mode withdraws (withdrawing: due
        takes every pair)."""
        watch = self.watch
        if not watch.holding() or (watch.pulling is not None and not watch.pulling.done()) or self.withdrawing():
            return
        rolling = watch.card()
        take: list[dict] = []
        for start in range(now - now % rolling.window_ms + rolling.window_ms, max(now + watch.near_ms(), watch.far_ms()) + 1, rolling.window_ms):
            take += [p for p in self.ledger.window_rows(rolling.slug_of(start))
                     if p["phase"] == "active" and now < int(p["cancel_ms"]) and p["slug"] not in self.placing
                     and not whole_side_filled(p) and not watch.took_whole(p)]
        if not take:
            return
        take.sort(key=lambda p: (int(p["cancel_ms"]), str(p["slug"])))
        take = take[:self.card_stop_batch()]
        watch.pulling = self.beside(self.pull_watch(take, watch.stop_words()), take)

    async def pull_watch(self, pairs: list[dict], why: str) -> dict:
        """check_watch's withdrawal: those of its pairs that rest still as it begins (one the loop has taken at its cancel time in between is the
        loop's). A fault of it is said, and what it left with an order out the loop takes on (asides_done) — it never ends the loop."""
        pairs = [p for p in pairs if p["phase"] == "active" and p["slug"] not in self.placing]
        if not pairs:
            return {}
        LOG.info("开盘前预挂：%s，撤 %s", why, rounds_text(map(record_key, pairs)))
        try:
            return await self.cancel_many(pairs, why, free=True, patient=False)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.error = f"指定地址出现就停：撤单出错（{core.clean_error(error) or type(error).__name__}），下一轮接着撤"
            return {}

    def watch_resume(self) -> str:
        """The owner's 恢复 BTC 5 分钟 (the control page, /preopen resume): Watch.resume's words, "" when the card was not stopped by it."""
        return self.watch.resume()

    def watch_held(self) -> str:
        """BTC 5-minute held by a watched address's stop, in a few words for the replies that do not lift it (/live resume); "" when it is not."""
        words = self.watch.stop_words() if self.watch.quoted() else ""  # (the card taken out of those quoted: nothing of it is held — nor shown)
        return f"{words}（恢复：{WATCH_RESUME}）" if words else ""

    async def watch_loop(self) -> None:
        """1.155.60 指定地址出现就停: Watch.turn every WATCH_TICK_S while the switch is on (a look a second while it is off: nothing is asked of
        Predict then). A fault of it is said and the next turn goes on — it never ends the mode. Its polls end with it."""
        try:
            while not self.stopped():
                try:
                    self.watch.turn()
                    self.watch.fault = ""
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    self.watch.fault = core.clean_error(error) or type(error).__name__
                    LOG.warning("开盘前预挂：指定地址出现就停：%s", self.watch.fault)
                await asyncio.sleep(WATCH_TICK_S if self.watch.on() and self.watch.quoted() else 1.0)
        finally:
            asks = list(self.watch.asking.values())
            for task in asks:
                task.cancel()
            await asyncio.gather(*asks, return_exceptions=True)
            if self.watch.dirty:  # (what it took since the stop, the lags: kept for the controller that follows — written every WATCH_SAVE_S otherwise)
                self.watch.save()

    def check_card_stops(self, now: int) -> None:
        """Each card's own loss line, judged as check_loss_stop judges the mode's — from the cancellation loop, twice a second, and
        at a loss booked (loss_booked). A card whose settled P&L of today (Beijing; Ledger.day_pnl_by_card: the mode's day figure,
        by card) is at or under −line is stopped for the rest of the day: the trip kept with the line, the figure and the time
        (keep_card_stops: a restart finds it) and told once; its windows that start before the day's end are withdrawn (due: a free
        withdrawal) and not quoted (card_stopped), every other card goes on. A later win of that card, a lowered line and a restart
        do not lift it; the card's line set to 0, or raised past the one it tripped at with the card's day above the new one, does,
        and an earlier day's trip is dropped (no word: the day began again). 1.155.54: a card of PREOPEN_HALVE_MARKETS goes on with half its
        size instead (the trip's ``half``: mark_card_stops) — the setting as it is now: picked or let go after the trip, that holds at once."""
        general, own = self.card_lines()
        stops = self.card_stops
        if not general and not own and not stops:
            return
        day, before, halves = self.beijing_day(), dict(stops), self.halved_cards()
        for key in [k for k, rec in stops.items() if rec.get("day") != day]:
            del stops[key]
        by_card = self.ledger.day_pnl_by_card(day)
        import live
        for key in sorted({*by_card, *stops} - {""}):
            # (1.155.25: a card's own line stands over every card's — off, 0.0 in own, too: that card is stopped by no line)
            line, pnl, rec = float(own[key]) if key in own else general, by_card.get(key, 0.0), stops.get(key)
            name, mine, half = card_name(key), bool(own.get(key)), {"half": True} if key in halves else {}
            if rec is not None and (not line or (line > float(rec.get("line") or 0) and pnl > -line)):
                open_yet = "还没到“距开场不足几秒不再新挂”的会重新挂"
                if not rec.get("half"):
                    again = "恢复挂这张卡，撤掉的场次" + open_yet
                elif self.half_sizes(key)[1] >= self.half_sizes(key)[0]:
                    again = "它本来就没减（每档已经是最小份数），照原样挂"
                elif len(self.half_levels(key)) < len(self.settings.levels_for(key)):
                    again = "恢复原来的份数，撤掉的档，场次" + open_yet
                else:
                    again = f"恢复原来的份数：今天按一半挂着的，撤掉后按原来的份数重新挂（{self.again_words(key)}）"
                if rec.get("half") and self.withdrawing():
                    again += "——不过预挂现在整个停着，恢复以后才挂"
                del stops[key]
                rec = None
                self.notify(f"▶️ 开盘前预挂：{name}的止损已解除——这张卡的当日止损线现在是 "
                            f"{usd_short(line) if line else '不停（这张卡选了不设线）' if key in own else '0（不设）'}，"
                            f"它今天预挂已结算 {live.money(pnl)}；{again}"
                            + (f"。这张卡今天再亏到 {live.money(-line)} 会再{'减半' if half else '停'}" if line else ""), key=f"preopen:card:lift:{key}:{now}")
            if line and pnl <= -line and (rec is None or line > float(rec.get("line") or 0)):
                on = {k: rec[k] for k in ("since", "keep") if k in rec} if half and rec is not None and rec.get("half") else {}  # (on half already: as it is)
                stops[key] = {"day": day, "line": line, "pnl": round(pnl, 6), "at": now, **half, **on}
                # (how it is lifted today — 1.155.25: every card's own line in the table under every card's line, picked or not; a card
                # held by every card's line may also be let go by that line, which is every card's)
                how = (f"在控制台“预挂”一组“每张卡的当日止损线”下面的表里，把{name}那一行改成大于 {usd_short(-pnl)}（这张卡今天已亏的数）的金额或“不停这张卡”"
                       + ("" if mine else f"；也可以把共用的那条线改到大于 {usd_short(-pnl)} 或改成 0（那条线管所有卡）"))
                told = f"开盘前预挂：{name}今天预挂已结算 {live.money(pnl)}，到了这张卡的当日止损线 {usd_short(line)}——"
                if half:
                    was, less = self.half_sizes(key)  # (at the smallest order already: nothing was halved, nothing to bring back)
                    self.notify(f"🌗 {told}按你选的“减半继续”，{self.half_words(key)}；别的卡照常。"
                                + (f"想今天恢复原份数：{how}，保存后马上恢复；" if less < was else "")
                                + "想让它今天停：在“到线后减半继续的卡”里点灭它。" + ("不改的话北京时间 0 点自动恢复。" if less < was else ""),
                                key=f"preopen:card:half:{key}:{now}")
                    continue
                self.notify(f"🛑 {told}只停这张卡："
                            "它今天开场的挂单撤掉、今天不再挂（撤单以 Predict 的确认为准；已成交的等结果照常结算），"
                            "明天（北京时间 0 点以后）开场的场次留着不动；别的卡照常。"
                            f"想今天恢复这张卡：{how}，保存后马上恢复；不改的话北京时间 0 点自动恢复。", key=f"preopen:card:stop:{key}:{now}")
            elif rec is not None and bool(rec.get("half")) != bool(half):  # 1.155.54: the card picked, or let go, with its line tripped already
                stops[key] = {**{k: v for k, v in rec.items() if k not in ("half", "since", "keep")}, **half}
                since = (f"它今天 {dt.datetime.fromtimestamp(int(rec.get('at') or 0) / 1000, core.BEIJING):%H:%M} 到了当日止损线 "
                         f"{usd_short(float(rec.get('line') or 0))}")
                self.notify(f"🌗 开盘前预挂：{name}改成“减半继续”——{since}，本来停到明天；现在{self.half_words(key, True)}。" if half else
                            f"🛑 开盘前预挂：{name}改成“停到明天”——{since}，本来减半继续；现在它今天开场的挂单撤掉、今天不再挂，"
                            "明天（北京时间 0 点以后）开场的场次留着不动。", key=f"preopen:card:{'half' if half else 'stop'}:{key}:{now}")
        if stops != before:
            self.keep_card_stops()

    def cards_stopped(self) -> list[str]:
        """The cards their own loss line holds today, by name ("BTC 5 分钟") and in the order of their keys: the control page's row
        and the resume's reply (LiveBot.preopen_page, live_command). (1.155.54: not those that go on with half their size: cards_halved)"""
        day = self.beijing_day()
        return [card_name(key) for key, rec in sorted(self.card_stops.items()) if rec.get("day") == day and not rec.get("half")]

    def stops_mark(self) -> tuple:
        """1.155.57: what tells whether a loss stop — the mode's own, a card's, a card on half its size — has been tripped or lifted since
        (LiveBot.preopen_page: the control page's copy of this mode's state goes by it)."""
        rec = self.loss_today() or {}
        return (self.beijing_day(), rec.get("at"), rec.get("line"),
                tuple((key, r.get("day"), r.get("at"), r.get("line"), bool(r.get("half"))) for key, r in sorted(self.card_stops.items())),
                self.watch.mark())  # (1.155.60: ...or a watched address's stop)

    def cards_halved(self) -> list[str]:
        """1.155.54: ...and those that go on today with half their size (PREOPEN_HALVE_MARKETS) — not one at the smallest order already."""
        day = self.beijing_day()
        return [card_name(key) for key, rec in sorted(self.card_stops.items()) if rec.get("day") == day and rec.get("half") and self.halvable(key)]

    def halvable(self, key: str) -> bool:
        """Whether half of the card's size is less than all of it: not where each level is Predict's smallest order already (half_shares)."""
        was, now = self.half_sizes(key)
        return now < was

    def card_day(self) -> dict:
        """1.155.25: the control page's table under every card's line (LiveBot.preopen_page) — each card's settled P&L of the Beijing
        day (Ledger.day_pnl_by_card, to the cent; a card with nothing settled today is not in it) and the cards their own loss line
        stopped today: {"pnl": {key: dollars}, "stops": {key: {"at", "pnl", "line"}}} — 1.155.54: "half" there for one that goes on with half
        its size, true ("least" for one that has no less to go on with: halvable)."""
        day = self.beijing_day()
        return {"pnl": {key: round(pnl, 2) for key, pnl in self.ledger.day_pnl_by_card(day).items() if key},
                "stops": {key: {"at": int(rec.get("at") or 0), "pnl": round(float(rec.get("pnl") or 0), 2), "line": float(rec.get("line") or 0),
                                **({"half": True if self.halvable(key) else "least"} if rec.get("half") else {})}
                          for key, rec in sorted(self.card_stops.items()) if rec.get("day") == day}}

    def keep_card_stops(self) -> None:
        """The cards' trips as they now stand: the ends of their days anew (mark_card_stops), and written to the ledger's settings
        (Ledger.kept) for a restart to find. A write that fails (a full disk) is said; this run holds the stops by the copy in
        memory all the same, as keep_loss the mode's. 1.155.54: with since when a card is on half its size (``since``), and the whole levels it
        keeps (``keep``; none: every level at half its shares) — its half stays of that kind, whatever is changed of its ladder today."""
        for key, rec in self.card_stops.items():
            if rec.get("half") and "keep" not in rec:
                half = self.half_levels(key)
                rec.update(since=self.now(), keep=[[f"{price:f}", f"{shares:f}"] for price, shares in half.values()] if len(half) < len(self.settings.levels_for(key)) else [])
        self.mark_card_stops()
        try:
            self.ledger.put(CARD_STOP_KEY, self.card_stops)
        except Exception as error:
            self.wrote(error, f"单张卡止损的记录没写进记录文件（这次运行照样按它停）：{core.clean_error(error) or type(error).__name__}")

    def card_loss_text(self) -> str:
        """/preopen's line of the cards' own loss lines, "" with none set and no card stopped: the line each card has, the cards
        with one of their own (1.155.25: and, every card's line set, those set to none), the cards stopped today, and the cards
        nearest their line (their settled P&L today). 1.155.54: and the cards that go on with half their size at it — those on half now."""
        general, own = self.card_lines()
        mine = {key: line for key, line in own.items() if line}
        free = [key for key, line in own.items() if not line] if general else []  # (with no line for every card, "none" is what it had anyway)
        line_of = lambda key: float(own[key]) if key in own else general
        day = self.beijing_day()
        stops = {key: rec for key, rec in self.card_stops.items() if rec.get("day") == day}
        halves = self.halved_cards()
        if not general and not mine and not stops:
            return ("\n单张卡止损：选了到线后减半继续的卡，但一条当日止损线也没设——线设了才会减半" if halves else "")
        import live
        by_card = self.ledger.day_pnl_by_card(day)
        hm = lambda ms: dt.datetime.fromtimestamp(int(ms or 0) / 1000, core.BEIJING).strftime("%H:%M")
        # (a stopped card's figure now, where a settlement since moved it: what its line has to pass to lift the stop)
        since = lambda k, r: (f"，现在 {live.money(by_card.get(k, 0.0))}" if abs(by_card.get(k, 0.0) - float(r.get("pnl") or 0)) >= 0.005 else "")
        near = sorted(((pnl + line_of(key), key, pnl) for key, pnl in by_card.items() if key and key not in stops and pnl < 0 and line_of(key)))[:3]
        figures = lambda k, r: f"{hm(r.get('at'))} 亏到 {live.money(float(r.get('pnl') or 0))}，线 {usd_short(float(r.get('line') or 0))}{since(k, r)}"
        halved = {key: stops.pop(key) for key in [k for k, r in stops.items() if r.get("half")]}
        sizes = lambda k: ("每边 {1:,.12g} 份，原来 {0:,.12g} 份" if self.halvable(k) else "每边 {0:,.12g} 份，已经是最小份数，没减").format(*self.half_sizes(k))
        # (the cards that go on with half their size at their line, of those quoted: by name, or all of them — and those of them with no line)
        quoted = sorted(k for k in self.settings.markets if k in halves)
        lined = [k for k in quoted if line_of(k)]
        names = lambda ks: "、".join(card_name(k) for k in ks[:6]) + (f" 等 {len(ks)} 张" if len(ks) > 6 else "")
        return ("\n单张卡止损：" + (f"每张卡当日止损线 {usd_short(general)}" if general else "没设所有卡共用的线")
                + ("（" + "；".join(part for part in (f"{'、'.join(f'{card_name(k)} {usd_short(v)}' for k, v in mine.items())} 用自己的" if mine else "",
                                                     f"{'、'.join(card_name(k) for k in free)} 不停" if free else "") if part) + "）" if mine or free else "")
                + ("；到线后减半继续的：" + ("在挂的卡都是" if len(lined) == len(self.settings.markets) else names(lined)) if lined else "")
                + (f"；{names([k for k in quoted if k not in lined])} 选了减半，但没有当日止损线，不会减" if len(lined) < len(quoted) else "")
                + ("；今天已停（只停它自己，北京时间 0 点恢复，或改大它的线）：" + "、".join(
                    f"{card_name(k)}（{figures(k, r)}）" for k, r in sorted(stops.items())) if stops else "" if halved else "；今天没有卡停")
                + ("；今天减半（只减它自己，北京时间 0 点恢复原份数，或改大它的线）：" + "、".join(
                    f"{card_name(k)}（{figures(k, r)}；{sizes(k)}）" for k, r in sorted(halved.items())) if halved else "")
                + ("；离线最近的：" + "、".join(f"{card_name(k)} 今天 {live.money(pnl)}（再亏 ${left:,.2f} 就{'减半' if k in halves else '停它'}）"
                                         for left, k, pnl in near) if near else ""))

    def hold(self) -> str:
        """Why no new pair goes out right now, for the status line: the pause (blocked), the account snapshot not read yet
        or stale, or the rate limiter's cooldown. Open orders on the account that nobody here placed (a manual order, an
        older version's) are not a hold since 1.126.0: they are shown, and their money is in the balance check."""
        if why := self.blocked():
            return why
        if self.unwritten_ms:  # 1.155.43: no order without its record — and the listings are looked at all the same (blocked would stop that)
            return f"记录写不进数据库（{self.unwritten_why}），写得进去就继续"
        if (left := self.yielding()) > 0:
            # 1.154.23, the rule taker first: no new pair in the seconds around a makers' moment — the windows listed at a quarter
            # hour are signed and sent in the very seconds the rule taker's offers show (two signatures and three saves a pair,
            # each on the event loop its order waits for); placed right after (the worker parks the candidate for that long)
            return f"规则吃单在抢单时刻，先让路（约 {left:.0f} 秒后继续）"
        if not self.account_at:
            if self.account_failed:
                return f"账户快照上次读取失败（{self.account_failed}），正在重读"
            # 1.154.8: how far the first read has come — 8,000 open orders are some 80 pages; the status re-reads and the known windows'
            # re-reads wait for it (first_snapshot_pending), the listing probes go on (what they find waits here, ahead of the backlog)
            paging = getattr(self.snapshot_client(), "__dict__", {}).get("paging") or {}
            pages = sum(int(paging.get(path) or 0) for path in ("/orders", "/v2/orders"))
            since = (self.now() - self.account_started_ms) // 1000 if self.account_started_ms else 0
            return "账户快照还没有读到（启动后第一次读取中" + (f"：已 {since} 秒、读了 {pages} 页挂单" if since or pages else "") + "）"
        if self.now() - self.account_at > self.account_stale_ms():
            return (f"账户快照过期（{(self.now() - self.account_at) // 1000} 秒前读到，每 {self.account_interval_s():.0f} 秒读一次"
                    + (f"，上次读了 {self.account_read_s:.0f} 秒" if self.account_read_s >= 1 else "") + "）")
        return "" if self.more_ready() else self.cooldown()  # (1.154.59: the first key cooling down, another of the mode's keys carries the pairs — lane)

    def yielding(self) -> float:
        """Seconds left in which the rule taker has the event loop to itself (the bot's rules_quiet, 1.154.23); 0.0 otherwise."""
        quiet = getattr(self.owner, "rules_quiet", None)
        try:
            return float(quiet() or 0.0) if callable(quiet) else 0.0
        except Exception:
            return 0.0

    async def give_way(self) -> None:
        """Waits out the rule taker's seconds (yielding; GIVE_WAY_MAX_S at the most) ahead of a piece of work that takes the
        event loop for a while in one go — the account snapshot's digest: a tenth of a second and more with 24,000 open orders."""
        began = time.monotonic()
        while (left := self.yielding()) > 0 and time.monotonic() - began < GIVE_WAY_MAX_S and not self.stopped():
            await asyncio.sleep(min(left + 0.05, GIVE_WAY_MAX_S))

    def snapshot_client(self) -> Any:
        """The client the account snapshot reads through (1.154.11): its own (snap_api, ahead of the mode's other reads on the key),
        unless the api was put in from outside (the tests): then that one, as before."""
        return self.snap_api if self.api is getattr(self, "api_made", None) else self.api

    def first(self) -> Any:
        """The client a fresh listing's probe and orders go out on (1.154.21): the mode's key, ahead of its low traffic — unless
        the api was put in from outside (the tests): then that one."""
        return self.first_api if self.api is getattr(self, "api_made", None) else self.api

    def borrow_why(self, spare_ms: int = 0) -> str:
        """Why the rule taker's key is not borrowed now ("" when it may be): none to borrow, a refusal's pause, its cooldown,
        the rule taker needing it within LEND_BEFORE_MS (KeyLending.why: the bot's one policy), or this mode's sign-in on it
        not made yet."""
        lent = self.lent_api
        if lent is None or (lent is self.lent_made and self.api is not getattr(self, "api_made", None)):
            return "没有可借的 Key"
        if self.fast() and self.read_pace >= FAST_BORROW_BELOW:
            # 1.154.60: that key is left to its taker (and to the orderbook feed's reads, which go there when the bot's key is short).
            # Not where the app's General limit leaves the mode few reads (the 1,000 tier: 360 a minute): the idle key's share
            # of that limit — kept for it in the mode's own pace (core.preopen_paces) — is then used through it, as before
            return "预挂自己的 Key 已经按 Predict 后台的限额在跑，用不着借"
        if why := self.lending.why(spare_ms):
            return why
        if getattr(lent, "blocked_until", 0.0) - time.monotonic() > 0:
            return "那把 Key 在限流冷却中"
        if not getattr(lent, "jwt", "signed"):
            return "那把 Key 还在登录" + (f"（上次没登上：{self.lent_warm_error}）" if self.lent_warm_error else "")
        return ""

    def lender(self) -> Any:
        """The client on the rule taker's key, while this mode may use that key (borrow_why); else None."""
        return self.lent_api if not self.borrow_why() else None

    def more_ready(self) -> list[Any]:
        """The mode's further keys' clients a request can go out on now (1.154.59), in their order: signed in, not in a 429's
        cooldown, not left alone after a refusal (more_off). None of the made ones while a client put in from outside stands
        for the mode's own (the tests: as with the borrowed key, borrow_why)."""
        if not self.more:
            return []
        now, stand_in = time.monotonic(), self.api is not getattr(self, "api_made", None)
        return [client for client in self.more
                if not (stand_in and any(client is made for made in self.more_made))
                and getattr(client, "blocked_until", 0.0) - now <= 0 and getattr(client, "jwt", "signed")
                and self.more_off.get(id(client), (0.0, ""))[0] <= now]

    def lane(self, home: Any, trade: bool = False, orders: bool = False) -> Any:
        """The client a request goes out on: ``home`` (one of this mode's first key) when that key has a token for it this
        instant, or when there is no other key; else the first of the mode's further keys with a token to spare (1.154.59);
        else the borrowed key's client when that key has one (1.154.21). Every key short: home — it waits there, as it always
        did. While the first key waits out a 429's cooldown (home would refuse the request itself) a further key takes it
        even without a token this instant — it waits for one there."""
        cooling = getattr(home, "blocked_until", 0.0) - time.monotonic() > 0
        # (``trade``, 1.154.60: an order — the bucket its key counts orders in, where that is not the key's one bucket: core.predict_pacer)
        if (self.lent_api is None and not self.more) or (not cooling and self.lane_pacer(home, trade, orders).spare(low=bool(getattr(home, "low", False)))):
            return home
        ready = self.more_ready()
        for client in ready:
            if core.predict_pacer(str(getattr(client, "api_key", "") or "")).spare():
                return client
        if cooling and ready:
            return ready[0]
        if trade and self.fast():
            return home  # (1.154.60: at Predict's limits the orders' bucket is thousands a minute — nothing is borrowed for an order)
        lent = self.lender()
        if lent is None or not core.predict_pacer(str(getattr(lent, "api_key", "") or "")).spare(low=True):
            return home
        self.lent_at.append(time.monotonic())
        return lent

    @staticmethod
    def lane_pacer(home: Any, trade: bool = False, orders: bool = False) -> Any:
        """The pacer a request on ``home``'s key takes its token from: ``orders`` (an order read, GET /orders…) its own where the
        key's order reads have a pace of theirs (core.predict_pacer_for, 1.154.97), else the orders' bucket or the key's
        (``trade``). 1.155.10 (outside audits, 12-04: B P2-01): lane and lane_wait looked at the orders' and cancels' pacer for
        an order read — the read, whose own pacer had tokens, was sent to a further key or held there while that bucket was busy."""
        key = str(getattr(home, "api_key", "") or "")
        return core.predict_pacer_for(key, "GET", "/orders") if orders else core.predict_pacer(key, trade)

    async def through(self, home: Any, call: Any, first: bool = False, trade: bool = False, orders: bool = False) -> Any:
        """``call(client)`` on the lane's client. The borrowed key refusing the request before anything is done with it — a
        429 or its cooldown, a 401 / 403 — is no answer about the request: it goes out once more on this mode's own key, and
        nothing more is borrowed for LEND_OFF_S (lent_refused). Any other failure is the request's own, raised as it is — a
        timeout, above all, is never sent again (an order may have been placed). ``orders``: an order read (lane_pacer)."""
        read = {"orders": True} if orders else {}  # (by name, an order read's alone: lane and lane_wait as they were for the rest)
        client = await self.lane_wait(home, first, trade, **read) if self.more else self.lane(home, trade, **read)
        if client is home:
            return await call(home)
        try:
            return await call(client)
        except Exception as error:
            if not (self.more_refused(client, error) if any(client is other for other in self.more) else self.lent_refused(error)):
                raise
        return await call(home)

    async def lane_wait(self, home: Any, first: bool = False, trade: bool = False, orders: bool = False) -> Any:
        """lane() — and, where none of the mode's keys has a token for the request this instant, the first of them to have one
        (1.154.59). Sent to wait on its first key's pacer, as with one key, a request sat there while the further keys' tokens
        came and went unused (only a request that asked at the right instant took one): a listing's 126 orders on four keys
        took 9.0 s where the keys together let them through in 6.4. So it looks again when the soonest of them is due
        (PredictPacer.wait_for). The borrowed key is taken as before — when it has a token at one of these looks, never
        waited for: how much of the rule taker's key this mode fills is not changed by this. What the request waited is
        written to its first key's pacer, as a wait there would have been (/diag: 等节拍).

        ``first``: a fresh listing's first-level order (place_pair). While one of those waits for a token, no other request
        takes one: with more pairs placed side by side than a listing has first levels, the workers left over began the
        deeper levels at once and their orders took the tokens the last first levels were waiting for (nine windows on two
        keys: the first levels all resting after 2.5 s, where the tokens were there for them in under one)."""
        began = 0.0
        own = self.lane_pacer(home, trade, orders)
        low = bool(getattr(home, "low", False))
        if first:
            self.firsts_waiting += 1
        try:
            while True:
                if not first and self.firsts_waiting and not self.stopped():
                    began = began or time.monotonic()
                    await asyncio.sleep(LANE_WAIT_MIN_S)
                    continue
                client = self.lane(home, trade, **({"orders": True} if orders else {}))
                ready = self.more_ready()
                if client is not home or not ready or own.spare(low=low) or self.stopped():
                    break
                waits = [own.wait_for(low=low), *(core.predict_pacer(str(getattr(other, "api_key", "") or "")).wait_for() for other in ready)]
                began = began or time.monotonic()
                await asyncio.sleep(min(LANE_WAIT_MAX_S, max(LANE_WAIT_MIN_S, min(waits))))
        finally:
            if first:
                self.firsts_waiting -= 1
        if began:
            waited = time.monotonic() - began
            own.waited += waited
            own.waits.append((time.monotonic(), waited))
        return client

    def more_refused(self, client: Any, error: BaseException) -> bool:
        """Whether a failure on one of the mode's further keys is that key's refusal of the request, unprocessed (through: it
        then goes out on the mode's first key). A 429 has put that client in its own cooldown, and the lane passes it by
        meanwhile; a 401 / 403 — a key withdrawn, or not this account's — leaves the key alone for MORE_OFF_S, and says so."""
        import live
        status, text = live.http_status(error), core.clean_error(error) or type(error).__name__
        if status not in (401, 403, 429) and "限流冷却中" not in text:
            return False
        if status in (401, 403):
            n = next((i for i, other in enumerate(self.more) if other is client), 0) + 2
            self.more_off[id(client)] = (time.monotonic() + MORE_OFF_S, f"拒绝了请求（HTTP {status}）")
            LOG.warning("开盘前预挂：第 %d 把 Key 拒绝了请求（HTTP %d），%d 分钟内不用它", n, status, int(MORE_OFF_S // 60))
            self.notify(f"⚠️ 开盘前预挂：第 {n} 把 Key（PREOPEN_API_KEYS 里的第 {n - 1} 把）拒绝了请求（HTTP {status}）——这把 Key 可能填错了、被收回了或不是这个账户的；"
                        f"{MORE_OFF_S / 60:.0f} 分钟内不用它，请求照常走其他 Key", key=f"preopen:key:{n}")
        return True

    def cancel_now(self) -> Any:
        """The client a window's cancel at its time goes out on: the mode's own (cancel_api) — or, while that key waits out a
        429's cooldown, one of its further keys' (1.154.59): a cancel does not stand twenty seconds for one key when another
        can carry it (the orders are the account's, whichever key asks). The tests' own cancel client: that one. 1.155.18 (the
        sixth outside audit, P1-01): "waits out" as a cancel waits (live.cancel_cooling — a read's 429 holds none), and a
        further key is passed by as its own cancel client would be held (more_cancel_ready), not as its reads are."""
        import live
        home = self.cancel_api
        if home is not self.cancel_made or live.cancel_cooling(home) <= 0:
            return home
        ready = self.more_cancel_ready()
        return ready[0] if ready else home

    def more_cancel_ready(self) -> list[Any]:
        """The further keys' cancel clients a cancel can go out on now (cancel_now, bulk_now): as more_ready, but a cooldown
        passes one by only where it would hold that cancel (live.cancel_cooling: a read's 429 there does not) — 1.155.18."""
        import live
        if not self.more:
            return []
        now, stand_in = time.monotonic(), self.api is not getattr(self, "api_made", None)
        return [other for client in self.more
                if (other := self.more_cancel.get(id(client))) is not None
                and not (stand_in and any(client is made for made in self.more_made))
                and live.cancel_cooling(client) <= 0 and live.cancel_cooling(other) <= 0 and getattr(client, "jwt", "signed")
                and self.more_off.get(id(client), (0.0, ""))[0] <= now]

    def more_keep_warm(self) -> None:
        """The further keys' clients signed in, and their tokens renewed before they expire, beside the loop (as the fresh
        listings' client: first_keep_warm) — the lane takes a key only once it is signed in, so no order waits for a sign-in.
        Every FIRST_WARM_S; a sign-in that fails is said in the status and tried again then."""
        import live
        if not self.more or time.monotonic() - self.more_warmed < FIRST_WARM_S or (self.more_warm is not None and not self.more_warm.done()):
            return
        if self.api is not getattr(self, "api_made", None) and all(any(client is made for made in self.more_made) for client in self.more):
            return  # (a stand-in for the mode's client, and none of the further ones put in with it: nothing to sign in)
        self.more_warmed = time.monotonic()
        clients = [c for client in self.more for c in (client, self.more_cancel.get(id(client))) if c is not None and callable(getattr(c, "ensure_auth", None))]

        async def warm() -> None:
            failed = ""
            for client in clients:
                try:
                    await live.signed_ahead(client, live.PredictApi.AUTH_AHEAD_S)
                except asyncio.CancelledError:
                    raise
                except Exception as error:  # (tried again FIRST_WARM_S on; until then the lane passes that key by)
                    failed = core.clean_error(error) or type(error).__name__
            self.more_warm_error = failed
        self.more_warm = asyncio.create_task(warm(), name="preopen-more-warm")

    def more_usage(self) -> list[str]:
        """What each of the mode's further keys carried in the last minute, and what keeps one from being used, for the status."""
        out, now = [], time.monotonic()
        for i, client in enumerate(self.more):
            pacer = core.PREDICT_PACERS.get(str(getattr(client, "api_key", "") or ""))
            off = self.more_off.get(id(client), (0.0, ""))
            hits = sum(1 for at, _ in pacer.limits if at >= now - 600) if pacer is not None else 0
            note = (f"{off[1]}，停用中" if off[0] > now else "限流冷却中" if getattr(client, "blocked_until", 0.0) - now > 0
                    else "还没登录上" + (f"：{self.more_warm_error}" if self.more_warm_error else "") if not getattr(client, "jwt", "signed") else "")
            out.append(f"第 {i + 2} 把 {pacer.last_minute() if pacer is not None else 0} 次" + (f"（{note}）" if note else "") + (f"（10 分钟内 429 {hits} 次）" if hits else ""))
        return out

    def lent_refused(self, error: BaseException) -> bool:
        """Whether a failure on the borrowed key is that key's refusal of the request, unprocessed (through): if so, the
        borrowing pauses."""
        import live
        status, text = live.http_status(error), core.clean_error(error) or type(error).__name__
        if status not in (401, 403, 429) and "限流冷却中" not in text:
            return False
        self.lending.off("那把 Key 被限流（429）" if status == 429 or "限流冷却中" in text else f"那把 Key 拒绝了请求（HTTP {status}）")
        return True

    def lent_last(self, seconds: float = 60.0) -> int:
        """The requests that went out on the borrowed key in the last ``seconds`` (the status, /diag)."""
        cut = time.monotonic() - seconds
        return sum(1 for t in self.lent_at if t >= cut)

    def lent_keep_warm(self) -> None:
        """The sign-in on the borrowed key made, and renewed every LEND_WARM_S, while that key may be borrowed — beside the loop:
        the first request sent there never waits for it (lender asks for the sign-in)."""
        import live
        lent = self.lent_api
        if lent is None or not callable(getattr(lent, "ensure_auth", None)) or time.monotonic() - self.lent_warmed < LEND_WARM_S:
            return
        if self.lent_warm is not None and not self.lent_warm.done():
            return
        if (why := self.borrow_why()) and not why.startswith("那把 Key 还在登录"):
            return
        self.lent_warmed = time.monotonic()
        clients = [lent] + ([self.lent_snap_api] if lent is self.lent_made and self.lent_snap_api is not None else [])

        async def warm() -> None:
            try:
                for client in clients:
                    await live.signed_ahead(client, live.PredictApi.AUTH_AHEAD_S)
                self.lent_warm_error = ""
            except asyncio.CancelledError:
                raise
            except Exception as error:  # (this mode's own sign-in: tried again LEND_WARM_S on, nothing of the lending paused for it)
                self.lent_warm_error = core.clean_error(error) or type(error).__name__
        self.lent_warm = asyncio.create_task(warm(), name="preopen-lent-warm")

    def first_keep_warm(self) -> None:
        """The fresh listings' client signed in, and its token renewed before it expires (AUTH_AHEAD_S: a quarter of an hour), beside
        the loop — 1.154.33 (an outside review, CR-10): its first order after a start, or after the token's end, went out behind a
        sign-in of its own (GET /auth/message, POST /auth: half a second, on the request that is about the queue position). Only
        the made client (first: the tests' own api is used instead) and once every FIRST_WARM_S; a sign-in that fails is tried
        again then (the order signs in itself, as before)."""
        import live
        client = self.first()
        if self.winding or client is not getattr(self, "first_api", None) or not callable(getattr(client, "ensure_auth", None)):
            return  # (winding down: nothing more is placed)
        if time.monotonic() - self.first_warmed < FIRST_WARM_S or (self.first_warm is not None and not self.first_warm.done()):
            return
        self.first_warmed = time.monotonic()

        async def warm() -> None:
            try:
                await live.signed_ahead(client, live.PredictApi.AUTH_AHEAD_S)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # (the order signs in itself: nothing waits on this one; said in /preopen check, not announced)
                self.errors.append((self.now(), f"新盘专用客户端登录失败：{core.clean_error(error) or type(error).__name__}"))
        self.first_warm = asyncio.create_task(warm(), name="preopen-first-warm")

    def own_keep_warm(self) -> None:
        """The mode's other clients on its key — the cancels', the batch withdrawals', the placements', the snapshot's — signed in and
        renewed ahead of their tokens' end as the fresh listings' client is (first_keep_warm), a client after the other, once
        every FIRST_WARM_S. 1.155.47 (the read-only audit, P2-005): each signed in inside the request that found its token at its
        end — for the cancel client a window's withdrawal at its cancel time, two requests ahead of the one that counts, and failing
        with them. Winding down too: the withdrawals are what is left to send then. Only the clients made here (the tests' own
        api and cancel client stand for the others); one that fails is noted, its request signs in itself, and it is tried again.
        First FIRST_WARM_S after the loop began: a start's requests — the listings, the account — go ahead of eight more on the key."""
        import live
        if self.api is not getattr(self, "api_made", None) or self.cancel_api is not self.cancel_made:
            return
        if self.own_warmed is None:
            self.own_warmed = time.monotonic()
        if time.monotonic() - self.own_warmed < FIRST_WARM_S or (self.own_warm is not None and not self.own_warm.done()):
            return
        self.own_warmed = time.monotonic()
        clients = [("撤单", self.cancel_api), ("批量撤单", self.bulk_api), ("挂单", self.api), ("账户快照", self.snap_api)]

        async def warm() -> None:
            failed: dict[tuple[bool, str], list[str]] = {}  # (its token still good, why) -> the clients': one line for all of them
            for name, client in clients:
                try:
                    await live.signed_ahead(client, live.PredictApi.AUTH_AHEAD_S)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    failed.setdefault((client.usable(), core.clean_error(error) or type(error).__name__), []).append(name)
            for (good, why), names in failed.items():
                self.errors.append((self.now(), f"{'、'.join(names)}用的登录" + ("续期没成功（旧登录还能用，每分钟再试）" if good else "没成功（每分钟再试）") + f"：{why}"))
        self.own_warm = asyncio.create_task(warm(), name="preopen-own-warm")

    def snapshot_lane(self) -> Any:
        """The client the next account snapshot is read through (1.154.21): the borrowed key's while that key may be borrowed
        for as long as the read takes — its pages (LEND_PAGE_S each, as the last read counted them) done LEND_BEFORE_MS before
        the rule taker needs the key — else this mode's own (snapshot_client).

        1.154.48 — and only while that key is not the others' meanwhile. Every placement waits on this read (a snapshot too
        old holds them all: 暂不新挂), and on the borrowed key its pages go last of all — behind the rule taker's own
        requests, the model trader's reads (a whole token each) and the orderbook feed's waiting ones. So: the first snapshot
        of a start on this mode's own key (the page count is not known yet, and nothing is placed before it); none there
        within LEND_OFF_S of one given up there as too slow (account); and none while the others' requests on that key in
        the last minute — all it let through, less this mode's own — pass LEND_SNAPSHOT_OTHERS of its pace."""
        own = self.snapshot_client()
        if self.borrow_why(int(self.lent_pages() * LEND_PAGE_S * 1000) + 60_000):
            self.snapshot_where = ""
            return own
        lent = self.lent_snap_api if self.lent_api is self.lent_made and self.lent_snap_api is not None else self.lent_api
        if not getattr(lent, "jwt", "signed"):
            self.snapshot_where = ""
            return own
        if not self.snapshots_done:
            self.snapshot_where = "在预挂自己的 Key 上读（启动后的第一份）"
            return own
        if time.monotonic() - self.lent_snapshot_slow < LEND_OFF_S:
            self.snapshot_where = "在预挂自己的 Key 上读（上次在借来的 Key 上读得太慢）"
            return own
        others, limit = self.lent_others(lent), core.PREDICT_RATE["per_min"] * LEND_SNAPSHOT_OTHERS
        if core.PREDICT_PACING and limit > 0 and others > limit:
            self.snapshot_where = f"在预挂自己的 Key 上读（借来的 Key 最近一分钟别处用了 {others} 次）"
            return own
        self.snapshot_where = "在借来的 Key 上读"
        return lent

    def lent_others(self, lent: Any) -> int:
        """The requests the others made on the borrowed key in the last minute: all its pacer let through (core.PredictPacer:
        the rule taker's own, the model trader's reads, the orderbook feed's, this mode's) less this mode's own there."""
        key = str(getattr(lent, "api_key", "") or "")
        return max(0, core.predict_pacer(key).last_minute() - self.lent_last()) if key else 0

    def first_snapshot_pending(self) -> bool:
        """Whether the first account snapshot since the start is still to come (1.154.8): every placement waits for it (hold), so
        the status re-reads (refresh_loop) and the known windows' re-reads (discover) leave it the key's budget — 11-17 after a
        restart: 427 windows parked on "账户快照还没有读到", the snapshot's 80-odd pages sharing the pace with a thousand windows'
        re-reads. FIRST_SNAPSHOT_GRACE_MS at most: a snapshot failing for good stops neither."""
        return not self.snapshots_done and not self.account_at and self.now() - self.started_ms < FIRST_SNAPSHOT_GRACE_MS

    def page_rows_note(self) -> str:
        """The rows Predict really gives a page of the open-order list, beside what LIVE_ORDERS_PAGE asks (1.154.7), for /preopen."""
        asked = int(getattr(self.snapshot_client(), "ORDERS_PAGE", 50) or 50)
        got = int(self.account_page_rows or 0)
        if not got:
            return ""
        return f"，每页 {got} 张" + ("" if got >= asked else f"（LIVE_ORDERS_PAGE={asked} 没生效：Predict 每页最多给 {got} 张）")

    def pages_remedy(self, client: Any) -> str:
        """1.155.50: what the owner can do about more open orders than one read of the account takes: a larger page, where Predict gives
        one (150 at the most, whatever is asked), else fewer orders."""
        import live
        asked, got = int(getattr(client, "ORDERS_PAGE", 50) or 50), int(self.account_page_rows or 0)
        larger = asked < live.PREDICT_PAGE_MAX and not 0 < got < asked
        return (f"把 Railway 的 LIVE_ORDERS_PAGE 从 {asked} 改成 {live.PREDICT_PAGE_MAX}，或者" if larger else "") + "少开几张卡、少几档"

    def pages_cut(self, client: Any, rows: int, pages: int, which: str = "") -> str:
        """1.155.50: the account's list not read to its end — the pages one read takes were not enough (PredictApi.paged): why nothing
        new is placed, and what to do. It said 分页未读取完整 and neither. (Within the 120 characters the standstill's notice quotes.)"""
        return (f"{which}挂单太多，一次读不完，先不挂新单：读了 {rows:,} 张、{pages:,} 页（最多 {int(getattr(client, 'ORDERS_PAGES_MAX', 0) or 0):,} 页）还没到底。"
                + self.pages_remedy(client))

    def pages_watch(self, client: Any, rows: int, pages: int, which: str = "") -> None:
        """1.155.50: the open orders near what one read takes (PAGES_NEAR of its pages): told ahead — past it every placement stops, and
        nothing said so before it did (12-18: 506 pages of the 600 there were). ``which``: "新协议的", the new protocol's own list, read
        right after the legacy one (whose word stands unless this one is near its end too)."""
        most = int(getattr(client, "ORDERS_PAGES_MAX", 0) or 0)
        near = most if most and pages >= PAGES_NEAR * most else 0
        self.pages_near = near or (self.pages_near if which else 0)
        if near:
            self.notify(f"⚠️ 开盘前预挂：账户{which}挂单已有 {rows:,} 张、{pages:,} 页，快到一次能读完的 {most:,} 页了。超过以后读不完账户，就不再挂新单（挂着的照样到点撤）。"
                        f"现在就能做的：{self.pages_remedy(client)}", key="preopen:pages")

    def account_interval_s(self) -> float:
        """How often the account snapshot is read: the poll, or ACCOUNT_PAGE_S a page when the open orders fill more pages
        than that allows (1.134.1: 23 pages every five seconds was most of the request volume)."""
        return max(float(self.settings.poll), self.account_pages * self.account_page_s())

    def lent_pages(self) -> int:
        """The pages of a snapshot that may be read on the borrowed key: the legacy list's (account)."""
        return self.account_pages - self.account_pages_v2

    def account_stale_ms(self) -> int:
        """How old a snapshot may be before nothing new is placed on it: twice its pace, the last read's own duration (the
        snapshot is dated from the read's start: sixty pages take a minute) and ten seconds, 30 s at least."""
        return max(30_000, int((2 * self.account_interval_s() + self.account_read_s) * 1000) + 10_000)

    def account_wait(self, spent_s: float, failed: bool) -> float:
        """Seconds from the end of a snapshot read to the start of the next: the pace less the read's own duration (1.136.1:
        the pace used to be waited after the read, so a minute's read made the cycle twice the pace and the snapshot stale at
        the end of each), a second at least; after a failed read, the poll or ten seconds."""
        if failed:
            return max(float(self.settings.poll), 10.0)
        return max(1.0, self.account_interval_s() - spent_s)

    def request_rate(self) -> float | None:
        """Requests a second over the last minute (both API wrappers; the cancellation loop samples the counters): what the
        rate limit is up against. None before a minute of samples."""
        if len(self.rate_samples) < 2:
            return None
        (t0, n0), (t1, n1) = self.rate_samples[0], self.rate_samples[-1]
        return (n1 - n0) / ((t1 - t0) / 1000) if t1 > t0 else None

    def cooldown(self) -> str:
        """The shared rate-limit cooldown (a 429 on any client): no request goes out, so no new pair is started."""
        left = getattr(self.api, "blocked_until", 0.0) - time.monotonic()
        return f"Predict 接口限流冷却中（{int(left) + 1} 秒后重试）" if left > 0 else ""

    def budget_problem(self, pair_usd: float | None = None, side_usd: float | None = None) -> str:
        """Why the next pair (the first level's unless given) does not fit: this mode's own cap (PREOPEN_MAX_OPEN_USD —
        1.132.1: its own, not the lesser of it and LIVE_MAX_OPEN_USD less the model trader's exposure; Predict locks no
        USDT for a resting order, the reservation is this mode's accounting), the USDT balance, the per-order cap."""
        pair_usd = self.settings.pair_usd if pair_usd is None else pair_usd
        side_usd = self.settings.side_usd if side_usd is None else side_usd
        limit = self.settings.max_open_usd  # 0: none (1.132.3) — the balance (one pair's worth) and the per-order cap still hold
        if limit and (reserved := self.risk()) + pair_usd > limit + 1e-9:  # (1.155.46, OPT-002: a walk of every record not accounted — one, not another for the words)
            return f"预挂资金上限不足：已预留 {reserved:.2f}U，再挂一场双边要 {pair_usd:.12g}U，限额 {limit:.12g}U（PREOPEN_MAX_OPEN_USD）"
        if (usable := self.usable_balance()) < pair_usd:  # 1.130.5: the account's open orders are each their own allowance (the money is taken at a match): one pair's worth is enough
            return f"可用USDT {self.usable_words(usable, '{:.2f}U')} 不够一场双边（{pair_usd:.12g}U）"
        if side_usd > self.owner.config.live_max_order_usd:
            return f"LIVE_MAX_ORDER_USD 小于每边 {side_usd:.12g}U"
        return ""

    def card_hold(self, rolling: Any) -> str:
        """Why a stock card's windows are not quoted now (""): its exchange price within PREOPEN_LIMIT_GAP_PCT of the day's
        limit up or down (the previous close ± the exchange's limit), or trading halted (the quote's own time standing
        still HALT_MS in session) — the window's direction is then no coin toss, and the resting bids would be hit by those
        who know. Judged on the bot's own exchange quote as last fetched (exchange_quote); with no fetch in the last minute
        nothing is judged, and a halt's hold lifts with a newer trade time."""
        limit, gap = float(getattr(rolling, "limit_pct", 0) or 0), float(self.settings.limit_gap_pct)
        if not gap or not getattr(rolling, "exchange", ""):
            return ""  # the guard off, or no exchange (the round-the-clock cards): nothing to judge
        q = self.exchange_quote(rolling)
        now = self.now()
        if q is None or not getattr(q, "last", None) or now - int(getattr(q, "fetched_ms", 0) or 0) > 60_000:
            # No exchange quote, or the feed itself is quiet: nothing to judge by. 1.155.30 (the eighth outside audit, 12-17): a
            # hold already in force stays while the stock trades continuously — check_cards lifted it on the first stale minute
            # (nothing judged read as nothing wrong), so a stock at its limit or halted had the next hour's windows bid again
            # whenever the feed failed. Out of the session it lifts (the feed is fetched in the session alone; the next one judges
            # anew); a card not held stays unheld (failing closed on every feed blip is the owner's call).
            held = self.card_holds.get(rolling.key, "")
            if held and self.in_continuous_trading(rolling, now):
                return held if held.endswith(STALE_HOLD) else held + STALE_HOLD
            return ""
        last, prev = float(q.last), float(getattr(q, "prev_close", None) or 0)
        if limit and prev > 0:  # an exchange with a daily price limit (1.134.0: HKEX has none — the halt rule alone)
            up, down = prev * (1 + limit), prev * (1 - limit)
            if last >= up * (1 - gap / 100):
                return f"{rolling.coin} 现价 {last:,.2f} 距涨停 {up:,.2f} 不足 {gap:g}%"
            if last <= down * (1 + gap / 100):
                return f"{rolling.coin} 现价 {last:,.2f} 距跌停 {down:,.2f} 不足 {gap:g}%"
        quoted = int(getattr(q, "quoted_ms", 0) or 0)
        if quoted and rolling.exchange and self.in_continuous_trading(rolling, now):
            quiet = core.quiet_ms(quoted, now, LUNCH.get(rolling.exchange))
            if quiet > HALT_MS:
                return f"{rolling.coin} 交易时段里成交时间 {quiet // 60_000} 分钟没动（临停或 VI）"
        return ""

    def unguarded_text(self) -> str:
        """1.155.49 (audit P2-023): the stock cards quoted here that have no exchange quote to be judged by, in words ("" for none):
        card_hold judges nothing without one, so a halt — or the day's limit — is not seen and their bids stay up through it, and
        nothing said so. Either EXCHANGE_TICKERS is set without the stock (the templates' had no 智谱 till now: the built-in
        value has), or its feed is quiet right now, while the stock trades. Told only (/preopen, its check): what the mode quotes
        and withdraws is as it was. The US cards are not among them: they have no exchange quote by design."""
        if not float(self.settings.limit_gap_pct):
            return ""  # the guard is off: said by its setting
        now, out = self.now(), []
        for rolling in core.preopen_cards():
            if rolling.key not in self.settings.markets or not getattr(rolling, "exchange", ""):
                continue
            kind = "涨跌停和临停" if getattr(rolling, "limit_pct", 0) else "临停"
            if rolling.symbol not in self.owner.config.tickers:
                known = core.parse_tickers(core.DEFAULT_TICKERS, (rolling.symbol,)).get(rolling.symbol)
                add = f"{rolling.symbol}={known.market}:{known.code}" if known is not None else f"{rolling.symbol}=市场:代码"
                out.append(f"{rolling.coin}——环境变量 EXCHANGE_TICKERS 里没有它，读不到交易所行情，{kind}时照样挂、不会撤；"
                           f"在 Railway 的 EXCHANGE_TICKERS 末尾加上 ,{add}（或删掉这个变量，用内置的）")
            elif (self.in_continuous_trading(rolling, now) and rolling.key not in self.card_holds
                  and ((q := self.exchange_quote(rolling)) is None or now - int(getattr(q, "fetched_ms", 0) or 0) > 60_000)):
                out.append(f"{rolling.coin}——交易时段里超过 1 分钟没读到交易所行情，读到之前判断不了{kind}")
        return "⚠️ 没有临停保护的股票卡：" + "；".join(out) if out else ""

    def exchange_quote(self, rolling: Any) -> Any:
        """The stock's exchange quote as the bot last fetched it (StockMarket.live: its newest print, with the time it was
        fetched — fetched only in the stock's session), None for none.

        1.155.10 (outside audits, 12-04: R08): card_hold judged the card's lead quote — what LEAD_QUOTE hands the card, None with
        it off, and None once the last trade is ten minutes old (live_quote, LIVE_STALE_MS). A halt's hold lifted itself at its
        tenth minute — the fetches still fresh, the trade time where the halt left it — and the next hour's windows were bid
        again through the halt; with LEAD_QUOTE off it never engaged; a stock locked at its limit and not trading lifted the
        limit's hold the same way. The quote as fetched has neither cut: held while it is fetched and its trade time stands still.
        1.155.49: a print the cards hold back as doubtful (core.JumpGuard: ``live`` keeps the one before it) is judged here as it
        was read, as ever: a stock that opens at its limit, or that stands still after a jump, is one to stay away from at once."""
        stocks, symbol = getattr(self.owner, "stocks", None), getattr(rolling, "symbol", "")
        live, doubted = getattr(stocks, "live", None), getattr(stocks, "doubted", None)
        if isinstance(doubted, dict) and symbol in doubted:
            return doubted[symbol]
        return live.get(symbol) if isinstance(live, dict) else None

    def in_continuous_trading(self, rolling: Any, now_ms: int) -> bool:
        """Whether the stock trades continuously now — inside a session segment, past its first five minutes (the first
        print after an open or the lunch break lags), before the closing auction (nothing prints there: KRX from 15:20,
        SSE from 14:57) — the only time a still quote means a halt (1.131.2: the KRX closing auction read as one every day)."""
        tz = dt.timezone(dt.timedelta(hours=core.STOCK_MARKETS[rolling.exchange].utc_offset))
        local = dt.datetime.fromtimestamp(now_ms / 1000, tz)
        holidays = self.owner.config.holidays.get(rolling.exchange, frozenset())
        for seg_open, seg_close in core.session_segments(rolling.exchange, local.date(), holidays):
            if seg_open <= now_ms < seg_close:
                return now_ms - seg_open >= 5 * 60_000 and local.time() < core.closing_auction_start(rolling.exchange, local.date())
        return False

    async def check_cards(self, now_ms: int) -> None:
        """The stock cards' holds (card_hold), every CARD_CHECK_MS: a card held has its resting pairs withdrawn (quoted again
        once the hold lifts: supersedable), and the discovery and the placement pass its windows by meanwhile. 1.155.44: each card's
        withdrawal is the cancellation loop's own (beside), and what a rate limit left of it the loop takes on as it does any
        other's (asides_done, pressed: in batches, at once; 1.155.18, the sixth outside audit, P2-05: those had waited their
        pair's retry, 15 s on and more)."""
        jobs: list[asyncio.Task] = []
        if now_ms - self.card_checked_ms < CARD_CHECK_MS:
            return
        self.card_checked_ms = now_ms
        for rolling in core.preopen_cards():
            # Audit PRE-ZHIPU-HALT: a card is passed over only when it has no exchange (the round-the-clock cards: nothing to
            # judge). 1.130.0 passed over the cards without a daily price limit, which then meant the same thing; 1.134.0 added
            # 智谱 (HKEX 2513: no daily limit, the halt rule alone — card_hold judges it so, PREOPEN.md promises it) but left
            # this filter as it was, so 智谱 was never held: its resting 49¢ bids stayed up, and new ones went out, through a
            # halt — the informed-flow case the guard exists for. card_hold itself skips the limit part when limit_pct is 0.
            if rolling.key not in self.settings.markets or not getattr(rolling, "exchange", ""):
                continue
            why = self.card_hold(rolling)
            if why:
                self.card_holds[rolling.key] = why
                active = [p for p in self.ledger.rows.values() if p["phase"] == "active" and p.get("key") == rolling.key
                          and p["start_ms"] - now_ms <= CARD_HOLD_NEAR_MS]  # the next hour's windows: a day's quotes are not thrown away over a halt
                if active:
                    # (1.155.14, A2: inside the loop's turn — one try each, as there; 1.155.44: beside it, as there)
                    jobs.append(self.beside(self.cancel_many(active, why, free=True, patient=False), active))
            else:
                self.card_holds.pop(rolling.key, None)
        await self.answers(*jobs)

    def before_send(self, body: dict) -> str:
        # 1.154.85 (an outside audit, 11-28): the first key's cooldown refuses an order only while none of the mode's further keys is
        # ready, as hold() judges it (1.154.59) — with one ready, the lane sends the order there. It refused every order here, the
        # pairs hold() let through included: both sides not_sent, the candidate dropped (a fresh listing re-found later, behind the
        # backlog). A request that would go out on the cooling key is refused by that key's own client (PredictApi.call and send: its
        # blocked_until); with no further key ready the borrowed key's too, here, as before. Cancels never pass here (POST /orders only)
        if why := self.blocked() or ("" if self.more_ready() else self.cooldown()):
            if why == self.withdrawing():
                self.stop_words = core.clean_error(why)
            return why
        digest = str(signed_of(body).get("hash") or "").lower()  # (1.155.38: a Predict-protocol body is not wrapped in data)
        pair = self.ledger.holder(digest)  # (by the hash index: this walked every record, four times a pair — Audit PRE-LEDGER-GROWTH)
        if pair is None or pair["phase"] != "active" or self.now() >= pair["cancel_ms"]:
            return "市场已进入撤单阶段，不再发送"
        # 1.154.26 (the audit of 11-18, 17): the entry cut-off (PREOPEN_ENTRY_SECONDS; BTC 5-minute's own) was judged when the
        # window was taken as a candidate — before the waits on an order's way: the allowance's read, the sign-in, the account
        # lock, a token of the key's pace. A window looked at 181 s before its start went out at 178, or — a slow read, a key
        # at its limit — up to the cancel time's own gate above. Judged again here, as the bytes are about to leave
        if int(pair["start_ms"]) - self.now() < self.settings.timing(str(pair.get("key") or "")).entry_cutoff * 1000:
            return "已过新挂的截止时间（等授权、登录或排队时过了），不再发送"
        if (why := self.card_holds.get(str(pair.get("key") or ""))) and pair["start_ms"] - self.now() <= CARD_HOLD_NEAR_MS:
            return why
        if why := self.line_holds(pair):
            return why  # 1.155.24: its card's own loss line tripped as the requests waited their turn
        if pair["expires"] * 1000 - self.now() < SEND_MIN_LEFT_MS:
            return "距订单签名到期不足 2 分钟（Predict 不收），不再发送"
        if self.now() - self.account_at > self.account_stale_ms():
            return "账户快照过期，不再发送"
        if self.settings.max_open_usd and self.risk() > self.settings.max_open_usd + 1e-9:  # (this mode's own cap, 1.132.1; the pair is reserved by now)
            return "最新资金限额不允许发送"
        # 1.154.85 (an outside audit, 11-28): ...and the USDT balance, as budget_problem judged it under the account lock (a pair's
        # worth: the pair's own price and size). A snapshot applied while the requests waited their turn — a fill elsewhere took the
        # USDT, a withdrawal — was not asked again: a $49 pair went out on a balance of 0, for Predict to refuse (余额不足: an outright
        # refusal, one of the level's MAX_ATTEMPTS, the level not quoted again for REFUSED_RETRY_MS). Not sent now: with neither side
        # out, nothing of the pair is kept and the window is placed again once the balance is back (budget_problem holds it till
        # then); a side already out is withdrawn, as at any of these gates
        price, shares = pair_quote(pair)
        if price and shares and (usable := self.usable_balance()) < 2 * price * shares - 1e-9:
            return f"可用USDT {self.usable_words(usable, '{:.2f}U')} 不够一场双边（{2 * price * shares:g}U），不再发送"
        # 1.155.18 (the sixth outside audit, P2-10): ...and the per-order cap and the market's bids against the balance, as the queue judged
        # them (budget_problem, room_problem) — LIVE_MAX_ORDER_USD lowered, or a snapshot with a smaller balance applied, while the
        # requests waited their turn: sent all the same, past the cap, or into Predict's invalidation of the market's bids past the balance
        if price and shares and price * shares > float(self.owner.config.live_max_order_usd) + 1e-9:
            return f"每边 {price * shares:g}U 超过 LIVE_MAX_ORDER_USD {float(self.owner.config.live_max_order_usd):.12g}U，不再发送"
        if why := self.room_problem(pair, 0.0):  # (the pair's own orders, on their way, among the market's bids: market_bids' pending)
            return why + "，不再发送"
        return ""

    def usable_balance(self) -> float:
        """The latest account snapshot's USDT balance less what fills took since it was read: this mode's own (spent_since) and the
        model trader's and the rule taker's (LiveBot.live_spent_besides). 1.155.18 (the sixth outside audit, P2-10): the wallet is
        one; each part took its own fills off the figure it read, none the others' — a $90 fill of the model trader's a moment
        ago left this mode's levels sized and sent on the $100 read before it, and Predict invalidated its bids past the balance.
        The balance itself where its read's time is not known (a snapshot of an older version, the tests' own figure)."""
        balance, at = float(self.balance), float(getattr(self, "balance_wall", 0.0) or 0.0)
        if not at:
            return balance
        spent = self.spent_since(at)
        besides = getattr(self.owner, "live_spent_besides", None)
        if callable(besides):
            with contextlib.suppress(Exception):
                spent += float(besides("preopen", at))
        return balance - spent

    def usable_words(self, usable: float, form: str) -> str:
        """usable_balance as a hold's reason words it (``form``: an amount's own). 1.155.50 (the second walkthrough): with the fills
        learned since the balance was read past what it read — the read is minutes old with thousands of orders open, and what the
        wins paid out since is not in it — it said 可用USDT -30.25U, 超过余额 $-30."""
        if usable >= 0:
            return form.format(usable)
        balance = float(self.balance)
        return f"{form.format(0)}（上次读到 {form.format(balance)}，之后的成交又用掉 {form.format(balance - usable)}，读到新余额再挂）"

    def spent_since(self, since_wall_ms: float) -> float:
        """USDT this mode's fills learned after ``since_wall_ms`` (the wall clock's ms) took — apply_fill's log, newest first."""
        out = 0.0
        for at, usd in reversed(self.spent_log):
            if at <= since_wall_ms:
                break
            out += usd
        return out

    def known(self) -> tuple[set[str], set[str]]:
        """The ids and the hashes of this mode's orders (1.154.20: from the ledger's index — the walk of every record's orders
        it replaces took 100 ms with 39,000 records, at every account snapshot and, until the model trader kept the answer by
        snapshot, at every step of its sync)."""
        ids, hashes = self.ledger.known()
        return set(ids), set(hashes)

    def following(self) -> tuple[set[str], set[str]]:
        """1.154.76 (an outside audit, P0-1): the ids and hashes of the orders this mode still follows — its records not accounted,
        their orders not ended — what its own withdrawal (withdraw_all) takes. /live cancel account leaves these to it and withdraws
        an order of an ended record still on the account's list as any stray one (known() names every record's, ended or not)."""
        ids: set[str] = set()
        hashes: set[str] = set()
        now = self.now()
        for pair in self.ledger.pending():
            for o in (pair.get("orders") or {}).values():
                if o.get("state") in TERMINAL and o.get("state") != "removed":
                    continue  # (a removal not read final yet is still this mode's to confirm)
                if o.get("state") == "removed" and int(o.get("gone_ms") or 0) and now >= self.final_read_ms(o, pair) + LATE_FILL_MS:
                    # 1.155.18 (the sixth outside audit, P2-01): ...for a while: one its final read should have ended a minute ago and
                    # the account's list still names (a removal Predict confirmed that did not take) is withdrawn by the command too
                    continue
                if o.get("id"):
                    ids.add(str(o["id"]))
                hashes.update(str(o[k]).lower() for k in ("hash", "api_hash") if o.get(k))
        return ids, hashes

    def unmanaged_rows(self, rows: list[dict]) -> list[dict]:
        import live
        ids, hashes = self.ledger.known()
        return [r for r in rows if str(r.get("id")) not in ids and live.order_hash_of(r) not in hashes]

    def health(self) -> dict:
        """1.155.27 (the seventh outside audit: backend 2, control page B3): the mode's state for the control page, each part cheap —
        whether it runs (alive; winding: why it winds down), what holds new pairs now (hold), the last placement error, and the
        reconciliation's latest line with the windows that did not match. The page held status() before — every record read, 0.1 to
        0.25 s on the event loop at 65,000 every 15 s — and never showed it; /preopen still answers with the whole of it."""
        out: dict = {"alive": bool(self.alive)}
        if self.winding:
            out["winding"] = str(self.winding)
        with contextlib.suppress(Exception):
            if self.alive and (why := self.hold()):
                out["hold"] = str(why)
        if self.error:
            out["error"] = self.error_text()[:300]
        with contextlib.suppress(Exception):
            out["reconcile"] = {"found": len(self.recon.found), "line": self.recon.line(self.reconciling()).strip()}
        return out

    def risk(self) -> float:
        """The money this mode may have tied up: every order that may exist (sent, or sent for all we know) at its full
        size, until its pair is accounted — by the final reads after a cancel (nothing filled) or by the official
        result. A refusal or a never-sent order ties up nothing."""
        total = 0.0
        for p in self.ledger.pending():  # (1.154.20: the records not accounted, not every record — Ledger.pending)
            if p.get("accounted"):
                continue
            price, shares = pair_quote(p)  # the pair's own size and price: a pair from older settings keeps its own figure
            side_usd = price * shares if price and shares else self.settings.side_usd
            total += sum(side_usd for o in p["orders"].values() if o["state"] not in NEVER_PLACED)
        return total

    def filled_by_outcome(self, days: int = 3) -> dict[tuple[str, int], float]:
        """The shares this mode's orders filled, by (market id, index set), for the windows of the last ``days`` days: the
        model trader's positions reconciliation counts them as recorded, not as fills of its own orders to adopt."""
        return fills_by_outcome(self.ledger.filled_rows(), self.now(), days)  # 1.154.22: over the records that filled anything, not every record

    def filled_in(self, markets: Any, days: int = 3) -> dict[tuple[str, int], float]:
        """filled_by_outcome's entries of some markets (their ids: 1.155.58), off their records alone: the same figures. The model trader asks
        for one market's of each record of its own it looks for (LiveBot.live_merged_away, live_unexplained) — with 57,000 records every
        one's fills were added up for each, 0.26 s of the event loop where measured, and forty such records looked for in a row held it
        for ten seconds — and for the listed positions' (LiveBot.side_look), every ten seconds with the control page open."""
        return fills_by_outcome(self.ledger.filled_rows(markets), self.now(), days)

    def unverified_outcomes(self, days: int = 3) -> set[tuple[str, int]]:
        """The outcomes where an order of this mode was sent and its fills are not known for certain (unverified_outcomes), over
        the records that have such an order (1.154.22), not every record."""
        return unverified_outcomes(self.ledger.unsure_rows(), self.now(), days)

    async def recheck_outcome(self, key: tuple[str, int], within_ms: int, reads: int = 4) -> float:
        """1.155.10 (outside audits, 12-04: A R04): this mode's orders on the outcome ``key`` (market id, index set) that ended in
        the last ``within_ms`` with less than their size filled, their records read once more — ``reads`` a call, each once a
        LATE_FILL_MS at the most — and what they show applied (apply_fill: a pair accounted at 0 goes back among those to
        settle). The read that ends a withdrawn order is made LATE_FILL_MS after it left the book (ended); a record showing a
        fill only after that was never read again ("not covered" there), and the model trader's positions check, finding the
        shares on the account and none in this ledger, booked them onto an order of its own on that side — matched by price,
        not a guess: never undone. It asks here before it does (LiveBot.live_late_fills (a)). The shares found beyond the
        ledger's."""
        if self.stopped():
            return 0.0
        now, found, due = self.now(), 0.0, []
        for pair in list(self.ledger.rows.values()):
            if str(pair.get("market_id") or "") != key[0]:
                continue
            size = float(pair_quote(pair)[1] or self.settings.shares)
            due += [(pair, o) for o in (pair.get("orders") or {}).values()
                    if int(o.get("index_set") or 0) == key[1] and o.get("state") == "final" and o.get("hash")
                    and float(o.get("filled") or 0) < size - 1e-9 and int(o.get("gone_ms") or 0) >= now - within_ms
                    and now - int(o.get("rechecked_ms") or 0) >= LATE_FILL_MS]
        for pair, order in due[:reads]:
            order["rechecked_ms"] = now
            before = float(order.get("filled") or 0)
            with contextlib.suppress(Exception):
                row = await read_order(self.cancel_api, order, pair)  # (1.155.38: /v2 for a Predict-protocol record)
                if isinstance(row, dict) and row:
                    self.apply_fill(order, row, pair)
            if float(order.get("filled") or 0) > before + 1e-9:
                found += float(order["filled"]) - before
                LOG.warning("开盘前预挂 %s：结束后再读订单记录，读到成交 %.2f 份（原策略核对持仓前）", pair.get("slug"), float(order["filled"]))
                with contextlib.suppress(Exception):
                    self.keep(pair)
        return found

    def daily_pnl(self) -> float:
        day = dt.datetime.fromtimestamp(self.now() / 1000, core.BEIJING).date().isoformat()
        return self.ledger.day_pnl(day)  # 1.154.20: over the day's records with a P&L, not every record (asked a dozen times a second)

    async def account(self) -> None:
        """The account snapshot: the open orders (every page) and the USDT balance, read outside the placement lock (1.133.0:
        a second or two of page reads every poll used to hold a placement at a listing), applied under it. The snapshot is
        dated when its read began: an order placed meanwhile is not judged by it."""
        import live
        fetched = self.now()
        self.account_started_ms = fetched  # 1.154.8: the hold's progress note
        client = self.snapshot_lane()  # 1.154.11: its own, ahead of the mode's other reads; 1.154.21: the borrowed key's while that key is idle
        try:
            # (on the borrowed key the pages go behind what else is borrowed there — leave — for half the read's own pace at the
            # most: a backlog's placements borrowing without end must not keep the snapshot from ever finishing)
            yielding, lent = None, client if client is not self.snapshot_client() else None
            if lent is not None and getattr(lent, "leave", 0.0):
                yielding = asyncio.get_running_loop().call_later(max(LEND_YIELD_MIN_S, self.lent_pages() * self.account_page_s() / 2), lambda: setattr(lent, "leave", 0.0))
            try:
                if lent is None:
                    rows = await client.orders("OPEN")
                else:
                    # 1.154.48: on the borrowed key for half the snapshot's own pace at the most — its pages wait there behind
                    # everyone else's, and a read that does not end leaves every placement held
                    rows = await asyncio.wait_for(client.orders("OPEN"), max(LEND_SNAPSHOT_MIN_S, self.lent_pages() * self.account_page_s() / 2))
            except asyncio.TimeoutError:
                if lent is None:
                    raise
                self.lent_snapshot_slow = time.monotonic()
                self.snapshot_where = "在预挂自己的 Key 上读（这次在借来的 Key 上读得太慢，中途改回）"
                client = self.snapshot_client()  # too slow there: the whole read on the mode's own, and the next ones too for a while
                rows = await client.orders("OPEN")
            except Exception as error:
                if lent is None or not self.lent_refused(error):
                    raise
                client = self.snapshot_client()  # the borrowed key refused a page: the whole read on the mode's own
                rows = await client.orders("OPEN")
            finally:
                if yielding is not None:
                    yielding.cancel()
                    lent.leave = LEND_SNAPSHOT_LEAVE
            if client is not self.snapshot_client():
                self.lent_at.extend([time.monotonic()] * max(1, int((getattr(client, "paged_stats", None) or {}).get("/orders", (0, 0))[0] or 0)))
            page = int(getattr(client, "ORDERS_PAGE", 50) or 50)
            # 1.154.7: the pages counted as requested, and the rows Predict really put on a full page (LIVE_ORDERS_PAGE asks for `page`;
            # a cap of the server's below it would halve nothing, and the pages reckoned as rows / page would read the snapshot twice
            # as often as ACCOUNT_PAGE_S means to)
            asked, full = (getattr(client, "paged_stats", None) or {}).get("/orders", (0, 0))
            if full:
                self.account_page_rows = full
            pages_read = asked or -(-len(rows) // page)
            if not client.orders_complete:
                raise core.RemoteError(self.pages_cut(client, len(rows), pages_read))
            self.pages_watch(client, len(rows), pages_read)
            pages_v2 = 0
            if v2 := self.v2_reads():
                # 1.155.38: Predict's new protocol lists its open orders apart (GET /v2/orders; /v1's list has none of them) — read on the
                # mode's own key, whole or not at all, each in /v1's shape (v2_row): its bids among the money reserved, its rows matched
                # to the records by hash, its fills applied, as the legacy rows are
                own = self.snapshot_client()
                listed = await own.predict_orders("OPEN")
                pages_v2 = int((getattr(own, "paged_stats", None) or {}).get("/v2/orders", (0, 0))[0] or 0)
                if not getattr(own, "predict_orders_complete", True):
                    raise core.RemoteError(self.pages_cut(own, len(listed), pages_v2, "新协议的"))
                self.pages_watch(own, len(listed), pages_v2, "新协议的")
                rows = [*rows, *(v2_row(r) for r in listed if isinstance(r, dict))]
            # 1.155.57 (an outside audit, 12-30: P1-03): both protocols' pages — the read takes them all. With the orders on the new one this counted
            # the legacy list's one page: 200 pages were read over and over, a second between, and the snapshot dated from each read's start was
            # past its time before the next was in: nothing new placed for more than half of it (账户快照过期)
            self.account_pages, self.account_pages_v2 = max(1, pages_read) + pages_v2, pages_v2
            await self.give_way()  # 1.154.23: the digest below holds the loop a tenth of a second and more — after the rule taker's seconds
            other = self.unmanaged_rows(rows)
            known_core = {str(t.get("live", {}).get("order_id")) for t in self.owner.sim_trades().values() if isinstance(t.get("live"), dict)} if other else set()
            rule_ids, rule_hashes = getattr(self.owner, "rules_known", lambda: (set(), set()))()  # the rule taker's orders (1.153.3)
            mine = known_core | rule_ids
            strangers = [r for r in other if str(r.get("id")) not in mine and live.order_hash_of(r) not in rule_hashes]
            unmanaged = len(strangers)
            detail = [order_brief(r) for r in strangers[:5]]  # /preopen check names them (1.132.1)
            reserved = 0.0
            whole: dict[str, float] = {}  # makerAmount -> the USDT of a buy order of it with nothing filled (1.154.20: worked out once an amount, not once an order)
            for row in rows:
                order = row.get("order") or {}
                if int(order.get("side") or 0) == 0:
                    amount_s, filled_s = str(row.get("amount") or "0"), str(row.get("amountFilled") or "0")
                    if filled_s == "0" and amount_s.isascii() and amount_s.isdigit() and amount_s.strip("0"):
                        # nothing filled of a whole positive amount — nearly every row (24,000 resting bids): the same figure the
                        # arithmetic below gives (1 − 0 / amount is 1), without three decimals and a division an order
                        maker_s = str(order["makerAmount"])
                        usd = whole.get(maker_s)
                        if usd is None:
                            usd = whole[maker_s] = float(D(maker_s) / live.WEI * (1 - D(filled_s) / D(amount_s)))
                        reserved += usd
                        continue
                    amount, filled = D(amount_s), D(filled_s)
                    if amount <= 0 or not 0 <= filled <= amount:
                        raise core.RemoteError("账户订单缺少有效数量，暂停新增订单")
                    reserved += float(D(str(order["makerAmount"])) / live.WEI * (1 - filled / amount))
            balance_wall = time.time() * 1000  # (1.155.18, P2-10: the fills learned after this are not in it — usable_balance)
            balance = float(await self.owner.live.chain.usdt_balance()) / live.WEI
        except Exception as error:
            self.account_at = 0
            self.account_failed = core.clean_error(error) or type(error).__name__
            raise
        self.account_read_s, self.account_failed = (self.now() - fetched) / 1000, ""
        self.snapshots_done += 1  # 1.154.8: first_snapshot_pending
        if self.snapshots_done == 1:
            self.first_snapshot_ms = self.now()  # 1.154.63: the listings found before this waited for it (the status's 发现→挂上)
        async with self.account_lock:
            self.unmanaged, self.open_reserved, self.balance, self.unmanaged_detail = unmanaged, reserved, balance, detail
            self.balance_wall = balance_wall
            listed = {str(r.get("id")) for r in rows}
            self.left_list.update(dict.fromkeys(self.listed_ids - listed, self.off_since(fetched)))
            while self.left_list and (old := next(iter(self.left_list.items())))[1] < fetched - LEFT_LIST_MS:
                del self.left_list[old[0]]
            self.listed_ids = listed
            self.account_rows, self.account_v2 = rows, v2
            by_hash = {digest: r for r in rows if (digest := live.order_hash_of(r))}
            filled: list[dict] = []  # 1.154.42: the pairs a fill (1.154.85: or an order's id) was read for, saved in one transaction below — a commit each before (a disk wait each, under the lock, on the event loop)
            try:
                for pair in self.snapshot_pairs(by_hash):  # 1.155.10: by the rows, not every record (A §4 (b))
                    changed = False
                    for order in pair["orders"].values():
                        row = by_hash.get(order.get("api_hash") or order["hash"])
                        if row is not None:
                            if not order.get("id") and row.get("id") not in (None, ""):
                                # 1.154.85 (an outside audit, 11-28: N01): an order on the account's list its record knows by hash alone — a
                                # placement whose answer went missing ("unknown"), or still on its way — takes its id from the list, as
                                # read_final and cancel_pair take it from the order's own record, and the pair is saved with it. The
                                # withdrawals go by id (removable_ids): without one it was in no batch — an emergency stop's, a pause's —
                                # and waited for a per-pair look-up by its hash
                                order["id"] = str(row["id"])
                                changed = True
                            before = order["filled"]
                            self.apply_fill(order, row, pair)
                            changed |= order["filled"] != before
                    if changed:
                        filled.append(pair)
            finally:  # (a row that cannot be read stops the walk, as before: the fills applied before it are saved all the same)
                self.keep(filled)
            self.account_at = fetched

    def snapshot_pairs(self, by_hash: dict[str, dict]) -> list[dict]:
        """The records the account snapshot's rows (``by_hash``: an open order's hash, lower case -> its row) can change — an
        order of theirs a row states a fill for, or whose id its record does not know yet — in the records' own order: those
        of account's walk of every record that its rows changed anything of, found by the rows.

        1.155.10 (outside audits, 12-04: A §4 (b)): that walk went through every record at every snapshot, under the lock every
        placement waits for — and a record with a fill never leaves them (archivable): 41 ms at 42,000 records, 110 at 84,000,
        growing for as long as the mode runs, where the rows are what is open now. A row with nothing filled whose id a record's
        order carries already changes nothing (apply_fill: a fill never shrinks; the id is there); the others are looked up
        by the ledger's hash index. Where it cannot answer for certain — a hash it keys no record by although one carries it
        (Predict's answer at the placement, api_hash, not the order's own hash; a hash two records hold), or the record found
        carrying it otherwise than the index counts — every record, as before."""
        ledger = self.ledger
        ids, carried = ledger.known()  # (the indexes in step with the records: reindexed if not)
        index, records = ledger.by_hash, ledger.rows
        found: dict[str, dict] = {}
        for digest, row in by_hash.items():
            if (row.get("amountFilled") == "0" and row.get("status") == "OPEN"
                    and ((rid := row.get("id")) in (None, "") or str(rid) in ids)):
                amount = row.get("amount")
                if isinstance(amount, str) and amount.isascii() and amount.isdigit() and amount.strip("0"):
                    continue  # (nearly every row: a resting order nothing of which has filled)
            slug = index.get(digest)
            pair = records.get(slug) if slug else None
            if pair is None:
                if digest in carried:
                    return list(records.values())
                continue  # none of this mode's (the model trader's, the rule taker's, a manual order)
            count, mine = 0, False
            for order in pair["orders"].values():
                own, answered = order.get("hash"), order.get("api_hash")
                count += (own == digest) + (answered == digest)
                mine = mine or (answered or own) == digest  # (the hash account looks an order up by)
            if count != carried.get(digest, 0):
                return list(records.values())
            if mine:
                found[slug] = pair
        return [pair for _, pair in sorted(found.items(), key=lambda kv: ledger.seq[kv[0]])]

    def resumable(self, pair: dict, rounds: dict | None = None) -> bool:
        """An active pair found at the start (a restart, a settings change) that keeps resting, its queue position with it:
        every order open with an id, the card still quoted, the size and price as the settings say, signed to expire no
        later than they say (the cancel time is derived again: adopt), the start still ahead. Anything else is withdrawn.

        1.154.54 — "no later", not "exactly when". 11-26 09:03: the cancel time set from 20 to 10 seconds before the start,
        and with it (the expiry must be 5 seconds nearer the start than the cancel) the expiry from 10 to 5. The expiry is in
        an order's signature, so not one resting pair was "as the settings say": 9,400 of them — every listed window of the
        next day at seven levels, each placed at its listing, first in the queue at its price — were withdrawn to be signed
        again, and the book was empty for hours (their final reads, 18,700 at the key's 220 a minute, then as many orders
        again). An order signed to leave the book EARLIER than the settings now say is the more careful one: it rests on,
        withdrawn at the new cancel time or at its own signed expiry, whichever is first (adopt), and the windows quoted
        from now on are signed as the settings say. One signed to stay LONGER than they say is withdrawn as before: the
        expiry moved away from the start is the operator asking for an earlier backstop.

        1.155.4: the judgement itself is differs' — this is its "nothing differs". What differs in a signed thing alone (a later
        expiry, another price or size, a level gone) is withdrawn as said here, unless PREOPEN_KEEP_PLACED keeps it (adopt).
        1.155.10: a pair one leg of which has ended with a fill rests on as it is, its other leg open with an id (differs)."""
        return self.differs(pair, rounds) == ""

    def differs(self, pair: dict, rounds: dict | None = None) -> str | None:
        """What an active pair found at the start differs from the settings in — resumable's judgement, said in three (1.155.4):

        - None: it is not to rest at all — its card off, its start passed, a window the rules keep out (the first after an open,
          a shut, a known lean, the weekend, a holiday), an order not open or without an id, or not signed for the amounts its
          record says. Withdrawn, whatever PREOPEN_KEEP_PLACED says.
        - "": nothing — as the settings say (resumable); and (1.155.10) a pair one leg of which has ended with a fill, its other
          open with an id, whatever its price, size or expiry: the leg left is the fill's hedge, not a quote to sign again.
        - "expiry": at its level's price and size, signed to expire later than the settings say now.
        - "ladder": another price or size than its level's now, or its level no longer in the ladder (its expiry later or not).

        The last two are what is signed into its orders and nothing else. They are withdrawn to be quoted again as the settings
        say — or, PREOPEN_KEEP_PLACED on, left resting as placed (adopt).

        1.155.4 — the owner, with BTC 5-minute's cancel time, signed expiry and entry cut-off on the control page: "比如改完这个设置
        可以选择新的市场才生效，旧的保持原样的 这样就不用全部重新挂了". A changed level or an expiry moved away from the start withdrew every
        resting pair it touched — a day's windows, each first in its queue — to sign them again: hours of final reads and
        placements, the book empty meanwhile (1.154.54 spared the expiry moved towards the start, 1.154.95 a level that only
        changed its place). With the switch on they rest on: the settings hold for what is placed from now on.

        ``rounds`` (1.155.55): what round_rules said of the rounds asked for so far, for a walk of many pairs (adopting)."""
        if self.now() >= pair["start_ms"]:
            return None
        at = (str(pair.get("key") or ""), int(pair["start_ms"]))
        if rounds is None or at not in rounds:
            rules = self.round_rules(*at)
            if rounds is not None:
                rounds[at] = rules
        else:
            rules = rounds[at]
        if rules is None:
            return None
        expires = int(pair.get("expires") or 0)
        if not expires:
            return None
        if one_sided(pair):
            # 1.155.10 (outside audits, 12-04: B P1-02): a leg ended with a fill is no reason to withdraw the pair's other one —
            # it rests on until it fills too or its cancel time (monitor_pair, 11-17), as it would have without this start. A
            # restart, a deploy or any setting saved withdrew it ("设置不同，撤掉后重新报价"), and a level with a fill is never
            # quoted again (supersedable): the hedge was gone for good. Taken over as it is, whatever its price, size or expiry
            # say against the settings now (what it holds is a position, not a quote: adopt has a word of its own for one kept as placed, "side")
            return ""
        late = expires > rules[0]  # signed to stay on the book longer than the card's expiry says now; 1.154.54: an earlier one rests on
        price, shares = pair_quote(pair)
        index = int(pair.get("level") or 0)
        ladder = self.settings.levels_for(str(pair.get("key") or ""))  # (1.154.37: BTC 5-minute's own, where set)
        level = ladder[index] if index < len(ladder) else None
        # not what the settings say at this level (a price or size changed, a level dropped): its own price and size then
        same = level is not None and float(level[0]) == price and float(level[1]) == whole_quote(pair)[1]
        if same and pair.get("half"):
            # 1.155.54: quoted at half its level's shares, its card on half its size: as the settings say while that is its level's size — the
            # card on half no longer, it makes room for the whole where there is time to quote that (due: half_over), and rests on where not
            level = (D(str(pair["price"])), D(str(pair["shares"])))
        if not same and (price <= 0 or shares <= 0):
            return None
        try:
            amounts = signed_amounts(*(level[:2] if same else (price, shares)))
        except (ValueError, ArithmeticError):
            return None  # (a record whose own price or size is no order's: nothing to keep it by)
        for order in pair["orders"].values():
            signed = signed_of(order.get("body"))  # (1.155.38: either shape; a whole-cent price and whole shares sign the same amounts on both)
            if (order["state"] != "open" or not order.get("id")
                    or str(signed.get("makerAmount")) != amounts[0] or str(signed.get("takerAmount")) != amounts[1]):
                return None
        return "ladder" if not same else "expiry" if late else ""

    def round_rules(self, key: str, start_ms: int) -> tuple[int, int] | None:
        """1.155.55: a round's part of differs' judgement, the same for every level of it (up to sixteen were each judged through the
        calendars). None: the settings and the calendars keep the round out now. Else until when its orders may be signed to stay on the
        book (unix seconds; 1.152.0: a card's own expiry) and when they are withdrawn (ms; 1.155.40: by the round's start as well, a US
        card's pre-market ones have a time of their own)."""
        rolling = next((r for r in core.preopen_cards() if r.key == key), None) if key in self.settings.markets else None
        if rolling is None:
            return None  # its card off
        holidays = self.owner.config.holidays.get(rolling.exchange, frozenset())
        if (session_opening(rolling, start_ms, holidays, open_quiet_ms(self.settings), self.settings)
                # 1.135.1: a first window after an open, quoted before the rule (or with it off; 1.151.1: it is never off): withdrawn
                or not rolling.exists(start_ms, holidays if rolling.exchange else frozenset())
                # 1.155.10 (outside audits, 12-04: R09): a window no session holds now — a holiday put into the calendar since it was
                # quoted (candidate_problem's 不在交易时段内): withdrawn, as PREOPEN.md says of 休市 (it rested on to its cancel time)
                or market_shut(rolling, start_ms, self.settings)
                # 1.150.1: gold's and oil's windows in CME's shut, quoted before the rule: withdrawn. 1.155.14 (美股 23 小时): and a US stock
                # card's outside the hours PREOPEN_US_HOURS says now — the night's, the pre-market's, the after-hours' with it switched to
                # regular — or one of its regular session's two auction windows under 23h
                or leaning_window(rolling, start_ms)  # 1.154.19: a window with a known lean (gold's 05:15 New York), quoted before the rule: withdrawn
                or not weekend_ok(self.settings, key, start_ms)  # 1.136.0: the weekend switched off since it was quoted (1.154.86: or to BTC's alone, this card not one)
                or off_hour(self.settings, start_ms)):  # 1.155.48: in the hours not quoted, set (or widened) since
            return None
        return (start_ms // 1000 - self.settings.timing(key).expiry_seconds,
                start_ms - self.settings.timing(key, start_ms).cancel_seconds * 1000)

    def kept_how(self, pair: dict) -> str:
        """Why a pair rests as placed since this start (adopt, PREOPEN_KEEP_PLACED): "ladder" / "expiry" (differs), 1.155.56: "side" (on one
        leg, of a level the ladder has no more); "" for a pair as the settings say — and for another record that has taken a kept one's key
        since (a level quoted again)."""
        entry = self.kept.get(str(pair.get("slug") or ""))
        return entry[0] if entry is not None and entry[1] == int(pair.get("created_ms") or 0) else ""

    def frozen_window(self, slug: str) -> bool:
        """1.155.4 (PREOPEN_KEEP_PLACED): whether a window still holds a pair kept as placed at another price, size or level than
        the ladder says now. Nothing is added to such a window (wanted_levels; unplaced does not count it): its levels are the
        old ladder's, and the new ladder's on top of them would be neither — 43¢ × 320 kept and 43¢ × 160 beside it, or a level
        twice where the ladder moved. It is quoted as the settings say once those pairs are gone (withdrawn and verified); the
        windows listed from now on are the new ladder's from the first. 1.155.54: and one of its levels withdrawn by its card's halving
        does not make it the settings' (own_left): it goes on with half of its own, and what was taken comes back as it was. 1.155.56: so
        does one on one leg whose level the ladder has no more ("side"), until it is withdrawn or the next start finds it filled up: the levels
        below have moved past it (relevel), and nothing else in the round says that it was placed under another ladder."""
        held = self.frozen.get(slug)
        if not held:
            return False
        for key in held:
            pair = self.ledger.rows.get(key)
            how = "" if pair is None else self.kept_how(pair)
            if how == "ladder" and (pair["phase"] == "active" or not pair.get("accounted")) or how == "side" and pair["phase"] == "active":
                return True
        if self.own_left(slug)[0]:
            return True
        self.frozen.pop(slug, None)
        return False

    def adopt(self) -> None:
        """The records found at the start: an active pair as the settings say is taken over (resumable) — and, PREOPEN_KEEP_PLACED
        on, one that differs from them in what is signed into its orders alone (differs: kept, 1.155.4); any other pair not
        at its end is withdrawn and reconciled (interrupted attempts included — a recovered record never gets a new salt)."""
        for _ in self.adopting():
            pass

    def adopting(self) -> Iterator[None]:
        """adopt's work, step by step: what waits for the event loop has its turn after each (run). 1.155.55: every setting saved is a
        start, and with 12,000 pairs resting (every card, thirteen levels, a day ahead) the look at them held the loop for 0.7 s, twice
        that on a busy machine. Whoever stops in the middle closes it (contextlib.closing): what it changed so far is saved then."""
        # 1.154.42: what the start changes is saved a transaction a thousand records (save_many), not a commit a record. 1.154.20
        # spared the restart with the settings as they were; a start with another cancel time, or another price or size at a
        # level, still saved every resting pair by itself — 12,000 commits in one stretch of the event loop, each a wait for
        # the disk (synchronous=FULL): 3.6 s on a fast disk, half a minute and more at 2 ms a commit, the whole bot standing
        # still (a changed setting on the control page is such a start). The records, and what the file holds once this has
        # returned, are the same; one saved here twice (an old one given its price, then its cancel time) is written once.
        changed: dict[str, dict] = {}
        rounds: dict[tuple[str, int], tuple[int, int] | None] = {}  # (differs: a round's rules looked up once)
        yield from self.relevel(rounds)  # 1.154.95: a deeper level whose price and size moved to another place in the ladder: its record moves with it
        yield
        keeps, now, began = bool(getattr(self.settings, "keep_placed", False)), self.now(), time.perf_counter()
        try:
            for pair in list(self.ledger.rows.values()):
                if time.perf_counter() - began > ADOPT_SLICE_S:
                    yield
                    began = time.perf_counter()
                if (pair.get("halved") or pair.get("trip") or pair.get("own")) and int(pair.get("start_ms") or 0) > now:
                    if self.halved_before(pair, keeps):
                        changed[pair["slug"]] = pair
                if not pair.get("price") or not pair.get("shares"):  # a record from before 1.128.0: its size and price, read off its orders, kept on it
                    price, shares = pair_quote(pair)
                    if price and shares:
                        pair.update(price=str(price), shares=str(int(shares) if shares == int(shares) else shares))
                        changed[pair["slug"]] = pair
                # 1.155.4 (PREOPEN_KEEP_PLACED): a pair that differs in what is signed into its orders alone rests on as placed
                how = self.differs(pair, rounds) if pair["phase"] == "active" else None
                if how == "" or (how and keeps):
                    # (1.154.54: ...or at its own signed expiry, for a pair signed to leave the book before the cancel time the
                    # settings say now — resumable: nothing rests past its signature, and nothing is asked of it after. A pair
                    # kept as placed is withdrawn at the cancel time the settings say now as well: the cancel time is this
                    # code's own, in no order, and a change of it never withdrew anything to be signed again)
                    cancel_ms = min(rounds[(str(pair["key"]), int(pair["start_ms"]))][1], int(pair["expires"]) * 1000)
                    if pair.get("cancel_ms") != cancel_ms:
                        # 1.154.20: saved only when its cancel time changes (the setting did). A restart with the same settings took
                        # over 12,000 resting pairs with a committed write each (synchronous=FULL: an fsync a pair, on the event loop)
                        # that changed nothing — the whole bot stood still for that long at every start, a deploy included
                        pair["cancel_ms"] = cancel_ms
                        changed[pair["slug"]] = pair
                    self.resumed += 1
                    self.resumed_windows.add(window_of(pair))
                    if keeps and one_sided(pair) and not self.in_ladder(pair):
                        how = "side"  # 1.155.56: on one leg, of a level the ladder has no more: its round stays as placed (frozen_window)
                    if how:
                        self.kept[str(pair["slug"])] = (how, int(pair.get("created_ms") or 0))
                        if how != "expiry":
                            self.frozen.setdefault(window_of(pair), set()).add(str(pair["slug"]))
                    if pair.get("key"):  # the listing horizon as the records know it: the status's 发布到, and the discovery's "beyond the listing", from the start
                        self.listed_by_card[pair["key"]] = max(self.listed_by_card.get(pair["key"], 0), int(pair["start_ms"]))
                elif pair["phase"] != "closed" and not pair.get("accounted"):
                    self.ledger.taken_off += pair["phase"] == "active"
                    pair.update(phase="closing", retry_ms=0, **({"reason": "设置不同，撤掉后重新报价", "free": True} if pair["phase"] == "active" else {}))
                    changed[pair["slug"]] = pair
            while len(changed) > ADOPT_CHUNK:
                self.keep([changed.pop(slug) for slug in list(itertools.islice(changed, ADOPT_CHUNK))])
                yield
        finally:  # (a record that cannot be judged stops the start, as before: what was changed before it is saved all the same)
            while changed:
                self.keep([changed.pop(slug) for slug in list(itertools.islice(changed, ADOPT_CHUNK))])

    def in_ladder(self, pair: dict) -> bool:
        """1.155.56: whether its card's ladder has a pair's level now, at its price and whole shares: the first as the first (differs), a deeper
        one at any deeper place (relevel)."""
        price, shares = whole_quote(pair)
        ladder = self.settings.levels_for(str(pair.get("key") or ""))
        return any(float(p) == price and float(q) == shares for p, q in (ladder[1:] if int(pair.get("level") or 0) else ladder[:1]))

    def halved_before(self, pair: dict, keeps: bool) -> bool:
        """1.155.54: what a start reads off a record of a round still ahead that a card's halving marked (note_halved, enqueue): since when that
        round is halved, or quoted on half (halved_rounds: it holds for a round as placed under another ladder alone — to_halve), whether one
        quoted at half its shares may rest (small), and whether the round is still another ladder's (frozen) — with PREOPEN_KEEP_PLACED off
        (``keeps`` false) none is, and the mark goes. Whether the record changed."""
        halved, window = pair.get("halved") or {}, window_of(pair)
        self.small = self.small or bool(pair.get("half"))
        if keeps:
            if since := max(int(halved.get("since") or 0), int(pair.get("trip") or 0)):
                self.halved_rounds[window] = max(self.halved_rounds.get(window, 0), since)
            if halved.get("own") or pair.get("own"):
                self.frozen.setdefault(window, set()).add(str(pair["slug"]))
            return False
        return bool([halved.pop("own", None), pair.pop("own", None)] != [None, None])

    def relevel(self, rounds: dict | None = None) -> Iterator[None]:
        """1.154.95 (the owner, a level put into BTC 5-minute's deeper ones: "比如里面我只新添加了一个 其它的不应该取消 直接加上一个新的"):
        a resting deeper level is judged by its place in the ladder (window#<index>: resumable) — a level put in above it, or one
        taken out, moved every level after it, and adopt withdrew them all to quote each again: their queue positions lost, every
        order's final read to wait for, the book empty meanwhile. Here, before adopt judges them, a resting deeper level whose price
        and size stand in its card's ladder now at another deeper place, and that is resumable there, moves to it: its record to
        the key of that place (Ledger.rename_many, one transaction), its level, and its attempt to the one after that key's last
        (its next supersession's name is a new one); a record standing on that key and not moving steps aside first, as a window
        quoted again does (key@attempt — one not as the settings say is withdrawn by adopt under that name). Moves up go the
        highest first, moves down the lowest first: a level's order is the ladder's, before and after, so each lands on a key
        left free. The first level never moves (its key is the window's own). What it moved, counted (relevelled): the status says.

        1.155.4 (PREOPEN_KEEP_PLACED): a record standing on the place that adopt will keep there as placed does not step aside —
        the level stays where it is, kept as well; a move to a place left free is made as ever.

        1.155.55: some RELEVEL_CHUNK records a transaction, whole rounds, and the event loop's turn after each (adopting): every level
        below one taken out of the ladder moves in every round of a day ahead, and 4,300 at once held the loop for 0.7 s. Each round is
        written whole, so a stop or a crash between two leaves rounds moved and rounds not — the next start moves those.

        1.155.56 (asked for by the owner, 12-30): a pair one leg of which has filled rests on whatever the ladder says (one_sided) — and with
        its level taken out it kept the place as well: the level below, which belongs there now, was not moved, then pushed off its own place
        by the next one and withdrawn (47¢ taken out: 46¢ gone from every round with a fill at 47¢, until 47¢ was put back). It steps aside
        (key@attempt) as any other record there does, and rests on under that name: also where the level that belongs there now has no pair
        resting to move (withdrawn by a pause, or the ladder's first: out_of_place), so that one is quoted there again."""
        moves: list[tuple[dict, str, int]] = []  # (the pair, its key now, its place now)
        loose: list[dict] = []  # (1.155.56: the pairs on one leg whose place is another level's, or of another size, now)
        for pair in list(self.ledger.rows.values()):
            index = int(pair.get("level") or 0)
            if pair["phase"] != "active" or pair.get("accounted") or "@" in str(pair.get("slug") or ""):
                continue
            ladder = self.settings.levels_for(str(pair.get("key") or ""))
            price, shares = whole_quote(pair)  # (1.155.54: its level's, for one quoted at half of them)
            if index < len(ladder) and float(ladder[index][0]) == price and float(ladder[index][1]) == shares:
                continue  # where it was: adopt judges it as ever
            if index < len(ladder) and one_sided(pair):
                loose.append(pair)
            if not index:
                continue
            at = next((i for i, (p, q) in enumerate(ladder) if i and float(p) == price and float(q) == shares), None)
            if at is None:
                continue  # not in the ladder now: adopt withdraws it
            pair["level"] = at
            try:
                ok = self.resumable(pair, rounds)
            finally:
                pair["level"] = index
            if ok:
                moves.append((pair, f"{window_of(pair)}#{at}", at))
        targets: dict[str, int] = {}
        for _, key, _ in moves:
            targets[key] = targets.get(key, 0) + 1
        moves = [m for m in moves if targets[m[1]] == 1]  # (two records for one place — never this code's doing: neither moves)
        moving = {str(pair["slug"]) for pair, _, _ in moves}
        # (a pair resting on the place as the settings say, or on one leg at that price — the same price twice in one window: no move there)
        moves = [m for m in moves if not ((held := self.ledger.rows.get(m[1])) is not None and str(held["slug"]) not in moving
                                          and held["phase"] == "active" and self.resumable(held, rounds)
                                          and not (one_sided(held) and whole_quote(held)[0] != whole_quote(m[0])[0]))]
        while moves and getattr(self.settings, "keep_placed", False):
            # 1.155.4: a record standing on the place, staying, and to be kept there as placed (differs) does not step aside — it
            # would rest on under a superseded record's name. The level that would have taken its place stays where it is (kept
            # too, adopt), and so does one that would have taken that level's: until none is left
            moving = {str(pair["slug"]) for pair, _, _ in moves}
            free = [m for m in moves if not ((held := self.ledger.rows.get(m[1])) is not None and str(held["slug"]) not in moving
                                             and held["phase"] == "active" and self.differs(held, rounds))]
            if len(free) == len(moves):
                break
            moves = free
        moving = {str(pair["slug"]) for pair, _, _ in moves}
        of_round: dict[str, list[tuple[dict, str, int]]] = {}  # (1.155.55: a round's moves together — its keys are its own)
        for move in moves:
            of_round.setdefault(window_of(move[0]), []).append(move)
        taken = {key for _, key, _ in moves}
        aside: dict[str, list[str]] = {}  # (1.155.56: of a round, the pairs on one leg that make room for a level with nothing resting to move there)
        for pair in loose:
            key, ladder = str(pair["slug"]), self.settings.levels_for(str(pair.get("key") or ""))
            if key not in moving and key not in taken and self.resumable(pair, rounds) and self.out_of_place(pair, float(ladder[int(pair.get("level") or 0)][0])):
                aside.setdefault(window_of(pair), []).append(key)
                of_round.setdefault(window_of(pair), [])
        if not of_round:
            return
        batch: list[tuple[str, str]] = []
        room = 0  # (1.155.56: the pairs on one leg that step aside, resting on)
        for window, part in of_round.items():
            had = room
            for key in [*(key for _, key, _ in part), *aside.get(window, ())]:
                held = self.ledger.rows.get(key)
                if held is not None and key not in moving:
                    name = f"{key}@{int(held.get('attempt') or 0)}"
                    if name in self.ledger.rows:  # (that attempt's name taken already: the one after the key's last)
                        held["attempt"] = self.ledger.attempt_after(key)
                        name = f"{key}@{held['attempt']}"
                    batch.append((key, name))
                    room += held["phase"] == "active" and one_sided(held)
            ups = sorted((m for m in part if m[2] > int(m[0].get("level") or 0)), key=lambda m: -int(m[0].get("level") or 0))
            downs = sorted((m for m in part if m[2] < int(m[0].get("level") or 0)), key=lambda m: int(m[0].get("level") or 0))
            for pair, key, at in [*ups, *downs]:
                batch.append((str(pair["slug"]), key))
                pair.update(level=at, attempt=self.ledger.attempt_after(key))  # (written with the move: rename_many saves the row as it stands)
            self.relevelled += len(part)
            self.ledger.levels_moved += len(part) + room - had
            if len(batch) >= RELEVEL_CHUNK:
                self.move(batch)
                batch = []
                yield
        self.move(batch)
        LOG.info("开盘前预挂：%s", "；另有 ".join(x for x in (f"{len(moves)} 档换到档位表里的新位置（价格份数没变），挂单留着" if moves else "",
                                                       f"{room} 档一边已成交，让出位置、另一边照挂" if room else "") if x))

    def out_of_place(self, pair: dict, price: float) -> bool:
        """1.155.56: whether a record with a fill stands on a place of the ladder that belongs to another level now, one at ``price``: its own
        level has moved (it is in the ladder still: one put in or taken out above it), or is gone from the ladder and the round has had
        ``price`` before (that level moved up). A fill holds its own price's place, no other's. False where neither is so: its level was given
        a price the round never had — and a level that has filled is not quoted again in that round, at another price or size either."""
        mine = whole_quote(pair)[0]
        return mine != price and (any(float(p) == mine for p, _ in self.settings.levels_for(str(pair.get("key") or "")))
                                  or any(whole_quote(p)[0] == price for p in self.ledger.window_rows(window_of(pair))))

    def makes_room(self, pair: dict, price: float) -> bool:
        """1.155.56: out_of_place of a record off the book (withdrawn, or filled on both sides) — every order of it read to its end, so that
        nothing is under way for it: it steps aside as the level at ``price`` is quoted there (enqueue). One that rests did at the start (relevel)."""
        return pair["phase"] != "active" and has_fill(pair) and all(order_verified(o) for o in pair["orders"].values()) and self.out_of_place(pair, price)

    def supersedable(self, pair: dict, strikes: int | None = None) -> bool:
        """A pair withdrawn before its window — a stop, a pause, a settings change, an external cancel — with the start
        still ahead: its record steps aside so the window is quoted again under a new salt. Not one Predict refused (a
        post-only order that would cross is refused again), not one with a fill (a position: that size is taken), and
        not with MAX_ATTEMPTS of the window's quotes ended by its own failure (``strikes``; window_strikes when not given:
        1.131.6, a withdrawal that was not its doing is free). Accounted means every order verified and nothing filled."""
        if pair["phase"] == "active" or not pair.get("accounted"):
            return False
        if pair["start_ms"] - self.now() < self.settings.timing(str(pair.get("key") or "")).entry_cutoff * 1000:
            return False
        if refused_pair(pair) and not self.refused_retry_due(pair):
            return False  # Predict's refusal, outright or deferred (monitor_pair): quoted again once refused_retry_due (1.154.65)
        if strikes is None:
            strikes = self.ledger.strikes().get(record_key(pair), 0)
        return strikes < MAX_ATTEMPTS

    def refused_retry_due(self, pair: dict) -> bool:
        """Whether a pair Predict refused is to be quoted again now (1.154.65): REFUSED_RETRY_MS since the refusal (an older
        record's: since it was made), its window starting REFUSED_RETRY_AHEAD_MS or more on. The failures' cap (a refusal is
        one) is supersedable's, as for every withdrawal."""
        since = int(pair.get("refused_ms") or pair.get("created_ms") or 0)
        return self.now() - since >= REFUSED_RETRY_MS and int(pair["start_ms"]) - self.now() >= REFUSED_RETRY_AHEAD_MS

    async def on_stop(self) -> None:
        """The way out: the orders are withdrawn when the mode is switched off or crashed; they stay on the book when the
        process is stopping or the owner restarts the mode for a settings change (keep_on_stop) — the signed expiry is the
        backstop, and the next controller takes them over (adopt)."""
        resting = [record_key(p) for p in self.ledger.rows.values() if p["phase"] == "active"]
        if self.owner.stopping.is_set() or self.keep_on_stop:
            LOG.info("开盘前预挂：%s挂单留在簿上（签名到期兜底，重启后接管）", rounds_text(resting))
            return
        if (not resting and not any(removable_ids(p) for p in self.ledger.rows.values() if p["phase"] != "closed")
                and not self.unknown_orders(self.now())):  # (1.155.14, A3: an order known by its hash alone may rest too — stop_unknown)
            return  # nothing left to withdraw (a wind-down that finished)
        until = time.monotonic() + STOP_CANCEL_S  # the whole way out, the fallback below included: STOP_CANCEL_S at most
        try:  # 1.141.0: in batches, a rate limit waited out (was cut after 12 s: a book of thousands mostly stayed)
            await self.cancel_all("预挂模式停止，撤销预挂单", free=True, deadline_s=STOP_CANCEL_S)
        except Exception as error:
            # Audit PRE-CRASH-WITHDRAW: this was contextlib.suppress — and the withdrawal fails exactly when the mode crashed on
            # a ledger it cannot write (a full disk, an I/O error, a read-only volume): cancel_many saves every pair before
            # it sends a removal, and each answer is saved inside the batch withdrawal, so the first write raised again, the
            # suppress swallowed it, and not one removal went out — every resting order stayed up, unmonitored and its
            # fills unbooked, until its signed expiry, while the crash notice said they were withdrawn. A removal needs no
            # record (save-first is for sending an order: place_pair), so what may still rest is withdrawn here with
            # nothing written; the next start reconciles the records against Predict, as after any stop.
            why = core.clean_error(error) or type(error).__name__
            LOG.error("开盘前预挂停止时撤单出错：%s；改为不写记录直接撤", why)
            self.error = f"停止时撤单出错：{why}；改为不写记录直接撤（下次启动时按 Predict 核对）"
            await self.remove_unrecorded(until)
        await self.stop_unknown(until)  # 1.155.14 (an outside audit, 12-07: A3)

    @staticmethod
    def read_cooling(api: Any) -> float:
        """Seconds ``api``'s rate-limit cooldown still holds an order read back (≤ 0: it goes): its cooling's figure for a GET,
        its blocked_until where it has no cooling (the tests' clients). 1.155.18 (the sixth outside audit, P2-06: stop_unknown)."""
        try:
            cooling = getattr(api, "cooling", None)
            if callable(cooling):
                return float(cooling("GET", "/orders"))
            return float(getattr(api, "blocked_until", 0.0) or 0.0) - time.monotonic()
        except Exception:
            return 0.0

    async def stop_unknown(self, until: float) -> None:
        """1.155.14 (an outside audit, 12-07: A3): on the way out (on_stop), the orders that may rest with no id to withdraw them by
        (unknown_orders: a placement whose answer went missing, or still on its way) looked up by their hash and withdrawn here —
        each such pair's cancel_pair awaited in turn, the soonest window first, until ``until`` (time.monotonic). cancel_all
        only started their reconciles (launch_reconcile: tasks, reconcile_gate's few at a time), and run() cancels every such
        task the moment on_stop returns: a crashed controller left such an order resting, unwatched and its fills unread, to its
        signed expiry — unless an account snapshot had found it by its hash first. The reconciles under way are cancelled first
        (as run() would a moment on): one of them holds its pair (cancelling) while it runs. Never raises — what is left is
        logged; run()'s way out goes on."""
        try:
            now = self.now()
            pairs = sorted((p for p in self.ledger.rows.values() if p["phase"] != "closed"
                            and now < (int(p.get("expires") or 0) * 1000 or int(p.get("start_ms") or 0))
                            and any(not o.get("id") and o.get("state") in {"unknown", "placing"} for o in (p.get("orders") or {}).values())),
                           key=lambda p: (int(p.get("cancel_ms") or p.get("start_ms") or 0), str(p.get("slug") or "")))  # (unknown_orders' own)
            if not pairs:
                return
            running = [task for key, task in self.settling.items() if key.startswith("cancel:") and not task.done()]
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            for pair in pairs:
                left = until - time.monotonic()
                if left <= 0:
                    break
                cool = self.read_cooling(self.cancel_api)
                if cool > 0:
                    # 1.155.18 (the sixth outside audit, P2-06): every look-up is a read the key's cooldown refuses — each pair's failed
                    # at once, and the whole pass was over in a millisecond with its budget unused (STOP_CANCEL_S: a minute), every
                    # order left as it was. The cooldown waited out first while the budget allows it; else nothing more can be read
                    if cool >= left:
                        LOG.warning("开盘前预挂停止：Key 冷却还要 %.0f 秒，超过剩下的 %.0f 秒，按哈希核对就此停下", cool, left)
                        break
                    await asyncio.sleep(cool)
                    left = until - time.monotonic()
                try:
                    await asyncio.wait_for(self.cancel_pair(pair, pair.get("reason") or "预挂模式停止，撤销预挂单", record=False), left)
                except Exception as error:  # (a look-up refused, a timeout, the bound: the next pair all the same)
                    LOG.warning("开盘前预挂停止时按哈希核对 %s 没成：%s", pair.get("slug"), core.clean_error(error) or type(error).__name__)
            try:  # (1.155.14, an independent re-check: what the look-ups found kept for the next start, when the ledger takes it)
                self.keep(pairs)
            except Exception as error:
                LOG.warning("开盘前预挂停止时按哈希核对的结果没写进记录（%s）；下次启动时按 Predict 核对", core.clean_error(error) or type(error).__name__)
            if k := self.unknown_orders(self.now()):
                LOG.warning("开盘前预挂停止：还有 %d 张下单结果未知的挂单没核对到（没有订单号；各自到期前仍可能挂着）", k)
        except Exception as error:
            LOG.error("开盘前预挂停止时核对结果未知的挂单出错：%s", core.clean_error(error) or type(error).__name__)

    async def remove_unrecorded(self, until: float) -> None:
        """on_stop's fallback (Audit PRE-CRASH-WITHDRAW): every order of this mode that may still rest (an id, not ended,
        the signed expiry ahead) withdrawn in batches, the soonest window first, until ``until`` (time.monotonic), with
        nothing written to the ledger — a removal is marked in memory only, so the crash notice and the status count what
        is left (resting_orders). Never raises: a failure is logged, and what is left is counted the same way."""
        import live
        try:
            now = self.now()
            pairs = sorted((p for p in self.ledger.rows.values() if resting_orders(p, now)),
                           key=lambda p: (int(p.get("cancel_ms") or p.get("start_ms") or 0), str(p.get("slug") or "")))
            by_id = {str(o["id"]): o for p in pairs for o in p["orders"].values() if o.get("id") and o.get("state") not in TERMINAL}  # (removable_ids)
            if not by_id:
                return

            def answered(removed: list[str], noop: list[str]) -> None:
                for oid in removed:
                    if oid in by_id:
                        self.off_book(by_id[oid])
            # patient whatever the count: the last try — no loop, no reconciliation follows — so a rate limit is waited out
            # and a failed batch tried again, within ``until`` (impatient, a few ids would not be sent into a cooldown at all)
            v2_ids = {str(o["id"]) for p in pairs if pair_v2(p) for o in p["orders"].values() if o.get("id")}  # (1.155.38: theirs under /v2)
            result = await self.remove_ids(self.bulk_client(), list(by_id), v2_ids, workers=BULK_WORKERS, patient=True,
                                           deadline=until, stop=self.owner.stopping.is_set, on_answer=answered, now_ms=self.now)
            LOG.warning("开盘前预挂不写记录直接撤：%d 张里撤掉 %d 张，%d 张已不在簿上，%d 张没撤成%s", len(by_id), len(result["removed"]),
                        len(result["noop"]) + len(result["unanswered"]), len(result["failed"]) + len(result["left"]),
                        f"（{result['errors'][-1]}）" if result["errors"] else "")
        except Exception as error:
            LOG.error("开盘前预挂不写记录直接撤单失败：%s", core.clean_error(error) or type(error).__name__)

    async def discover(self, probe_only: bool = False) -> None:
        """One discovery pass: first each card's next listing (the windows beyond the latest known listed, concurrently across
        cards, each candidate queued the moment it is found — the queue position), then, unless ``probe_only`` or a listing
        is expected any second (sprinting), the known-listed windows with a level still to quote, DISCOVER_READS a pass.
        Not listed, a card's later windows are asked only in a full scan (every FULL_SCAN_MS, up to MISS_STOP unlisted in a
        row); between full scans each card's first unlisted window alone is asked."""
        full = self.now() - self.full_scan_ms >= FULL_SCAN_MS
        if full:
            self.full_scan_ms = self.now()
        if why := self.cooldown():
            self.scan_note_ms = self.now()
            self.scan_note = f"{hms(self.scan_note_ms)} 没扫：{why}"
            return
        st = self.scan_state
        st.update(reads=0, asked=0, found=0, deferred=0, pending=0, stopped="", probed=0, answered=0, failed="", passed=0, past=self.goes_past())
        self.scan_no += 1
        self.faults_over()
        known_before = dict(self.listed_by_card)  # the latest windows known listed as this pass starts: a window beyond them is a listing seen now
        # record (a window's level) -> the attempt after its last record, the superseded ones included: an attempt that left no
        # record is not reused (its salt would be the first attempt's). 1.154.20: asked of the ledger's index as a candidate is
        # queued (Attempts), and the failures counted from the records that have one (Ledger.strikes) — both were worked out by
        # walking every record at each pass, twice a second while a listing is expected: 39,000 records, some 40 ms a pass
        attempts = Attempts(self.ledger)
        strikes = self.ledger.strikes()  # 1.131.6: the cap counts failures, not the salt's attempts
        sprint = self.sprinting()  # judged as the pass begins: a pass that started for a listing stays with the listings (the next tick re-reads)
        self.scanning = True
        try:
            self.apart_begin()
            await self.probe_listings(known_before, full, attempts, strikes, st)
            if not st["asked"] and not st["passed"]:  # (1.155.47: nor one left to a read beside the pass)
                self.scanned_ms = self.now()
            if (not probe_only and not st["stopped"] and not sprint and len(self.queued) <= self.reread_queue_max()  # 1.154.2: not while a long queue waits
                    and not self.first_snapshot_pending()):  # 1.154.8: nor before the first snapshot (it holds every placement: its pages first)
                self.rescan_ms = self.now()
                await self.reread_known(known_before, attempts, strikes, st)
        finally:
            self.scanning = False
            if self.apart_task is not None:
                self.apart_task.cancel()
                self.apart_task = None
            self.scan_note_ms = self.now()
            self.scan_note = (f"{hms(self.scan_note_ms)} 探 {st['probed']} 卡、读 {st['asked']} 场，找到 {st['found']} 档"
                              + (f"，还有 {st['deferred']} 场下次再读" if st["deferred"] else "") + (f"，{st['pending']} 档在等撤单核对" if st["pending"] else "")
                              + (f"；停在 {st['stopped']}" if st["stopped"] else ""))

    def wanted_levels(self, slug: str, start: int, strikes: dict, st: dict, card: str = "") -> list[tuple[str, int, D, D]]:
        """The levels of a window to quote now: (record key, level, price, shares) — not queued, not quoted, not past the
        failures cap, not waiting on a withdrawal's reconciliation (counted as pending), the deeper ones only near the start.
        ``card``: the window's card, whose ladder it is (levels_for — BTC 5-minute's own, 1.154.37)."""
        wanted = []
        rows = None  # (the window's records: read once, when a level is about to be wanted)
        # (round_levels: nothing for a card its own loss line stopped today (1.155.24: check_card_stops), nor for a window holding pairs kept as
        # placed under another ladder (1.155.4: PREOPEN_KEEP_PLACED) — as it is until they are gone; 1.155.54: half of them for a card on
        # half its size, and of a window as placed what that halving took of it; levels_due: the deeper ones only near the start)
        for level, (price, shares) in self.levels_due(slug, card, start, self.now()).items():
            key = slug if level == 0 else f"{slug}#{level}"  # sorts after the first level's key, before the next's
            if key in self.queued or strikes.get(key, 0) >= MAX_ATTEMPTS:
                continue
            held = self.ledger.rows.get(key)
            if held is not None and not self.supersedable(held, strikes.get(key, 0)) and not self.makes_room(held, float(price)):
                if held["phase"] != "active" and not held.get("accounted"):
                    st["pending"] += 1  # withdrawn, its final reads not in yet: quoted again once they are
                continue
            if rows is None:
                rows = self.ledger.window_rows(slug)
            if others := [p for p in rows if p is not held and self.holds_price(p, key, float(price), lambda: self.whole_shares(slug, card, level, price, shares), strikes)]:
                if any(p["phase"] != "active" and not p.get("accounted") for p in others):
                    st["pending"] += 1
                continue
            wanted.append((key, level, price, shares))
        return wanted

    def holds_price(self, pair: dict, key: str, price: float, whole: Any, strikes: Mapping[str, int]) -> bool:
        """Whether another record of the round keeps the level at ``price`` from being quoted at ``key``.

        1.155.10 (outside audits, 12-04: B P1-03(1)): a level put in or taken out above it moves a level to another key, and "有成交的不再报"
        was asked of that key's record alone: one that had filled (resting on, being withdrawn, or closed with the result to come) was
        bid again beside its fill, up to twice the size. Not over a record of its price and size (``whole``: 1.155.54, the level's whole
        shares — one filled at half of them, or before its card went on half, is that level's as well) that is not to be quoted again
        (supersedable).

        1.155.56 (asked for by the owner, 12-30): nor over one under this very key that stepped aside (key@attempt) — a level taken out with one
        side filled and put back was quoted a second time beside its fill; nor beside one of its price that rests, is not read to its end or has
        a fill, whatever its size (a ladder has a price once: taken out and put back with other shares, it is the same level)."""
        mine, shares = whole_quote(pair)
        if mine != price:
            return False
        if rests_or_filled(pair):
            return True
        return record_key(pair) != key and shares == float(whole()) and not self.supersedable(pair, strikes.get(record_key(pair), 0))

    async def probe_listings(self, known_before: dict, full: bool, attempts: dict, strikes: dict, st: dict) -> None:
        """Each card's windows beyond its latest known listing, in start order, the cards side by side: the next listing is
        found within a probe of its appearance and queued at once (1.133.0: it used to wait behind the older windows' reads,
        and for the end of the pass)."""
        per_card: dict[str, list[tuple[Any, int]]] = {}
        for rolling, start in window_starts(self.now(), self.owner.config, self.settings, self.windows_kept):
            # (1.155.24: nor a window of a card its own loss line stopped — card_stopped. Left in, wanted_levels passed it by unasked:
            # as its group's sentinel the card was never seen listed, and the cards that follow it were read by the minute's full scan alone)
            if (start > known_before.get(rolling.key, 0) and not (self.card_holds.get(rolling.key) and start - self.now() <= CARD_HOLD_NEAR_MS)
                    and not self.card_stopped(rolling.key, start) and not self.watch_stops(rolling.key, start)):  # (1.155.60: nor one a watched address's stop holds)
                per_card.setdefault(rolling.key, []).append((rolling, start))
            elif (self.read_faults and self.read_faults.get(slug := window_slug(rolling, start), {}).get("probe")
                    and not (self.card_holds.get(rolling.key) and start - self.now() <= CARD_HOLD_NEAR_MS)
                    and self.wanted_levels(slug, start, strikes, st, rolling.key)):
                # 1.155.47: one whose read failed at its listing, later ones of its card listed since — still asked for with the listings:
                # the known windows are not read while a long queue waits, or a listing is expected (discover)
                self.passed_over(slug, st)
        st["probed"] = len(per_card)
        for key in list(self.awaiting):
            if key not in per_card:
                self.awaiting.pop(key)  # nothing beyond the known listing in the range: nothing to wait for
        # the cards whose next windows start together are listed together (11-06: BNB, BTC and ETH at 19:31:44 alike): one of them, the
        # pass's sentinel, is probed; the rest are read the moment it is seen listed — a fifth of the probes, no later a find (1.134.1)
        groups: dict[tuple[int, int], list[str]] = {}
        for key, items in per_card.items():
            groups.setdefault((items[0][0].cycle_ms, items[0][1]), []).append(key)  # 1.142.0: a quarter hour's listing says nothing of an hour's
        self.probe_turn += 1
        leaders: dict[str, list[str]] = {}  # sentinel -> the cards that follow it (a full scan, once a minute, reads every card itself)
        for keys in groups.values():
            keys.sort()
            # (1.155.47: a card whose next window could not be read the last time is no sentinel while another of its group can be)
            able = [k for k in keys if window_slug(*per_card[k][0]) not in self.read_faults] or keys
            leader = able[self.probe_turn % len(able)]
            if full:
                leaders.update({k: [] for k in keys})
            else:
                leaders[leader] = [k for k in keys if k != leader]

        async def one_card(items: list[tuple[Any, int]]) -> bool:
            """A card's windows asked in start order; True: a read that failed ended it, before the windows behind that one."""
            misses, first = 0, True
            for rolling, start in items:
                if misses >= (MISS_STOP if full else 1) or st["stopped"]:
                    return False
                slug = window_slug(rolling, start)
                if self.now() - self.skipped_at.get(slug, 0) < SKIP_RETRY_MS:
                    continue  # judged no candidate a moment ago: not read again every poll
                wanted = self.wanted_levels(slug, start, strikes, st, rolling.key)
                if not wanted:
                    continue
                if self.passed_over(slug, st):  # 1.155.47: its last read failed: asked beside this pass, the card's next one here
                    if self.silent() and not st["past"] and not self.faulty(slug):
                        return False  # (nobody answered, and its read beside the last pass still out: waited for as this pass's own would be)
                    first = first and self.faulty(slug)  # (a single failure: what the card waits for — awaiting — is this window still)
                    continue
                st["asked"] += 1
                again = self.asked_here(slug)
                asked_ms = self.now()  # (1.154.90: a probe answered "not listed" — the listing came after this moment: miss_ms)
                try:
                    # (1.154.21: a listing's probe ahead of the mode's low traffic on its key — first — or on the borrowed key)
                    market = await self.through(self.first(), lambda api: category_market(api, slug))
                except Exception as error:
                    said = self.read_failed(rolling, start, slug, error, st, probe=True)
                    st["failed"] = st.get("failed") or said
                    return True  # this card's pass ends here (a 429, the cooldown, a timeout): what was found is queued, the rest read next time (walk)
                self.read_answered(slug, st)
                self.scanned_ms = self.now()
                if market is None:
                    self.listing_missed(slug, asked_ms)
                    if first:  # the card's next window is in the range and not listed yet: Predict lists it about a minute on — the sprint (poll_wait)
                        self.awaiting[rolling.key] = start - self.settings.timing(rolling.key).ahead_minutes * 60_000
                    first = False
                    misses += 1
                    continue
                first = False
                misses = 0
                if not again or (wanted := self.wanted_levels(slug, start, strikes, st, rolling.key)):  # (asked beside the passes too: not queued twice)
                    self.listing_found(rolling, start, slug, market, wanted, known_before, attempts, st)
            return False

        reading, over = len(leaders), asyncio.Event()  # 1.155.47: the cards being read for (one that waits to be taken up again is not); set while there are none

        def begun(cards: int) -> None:
            nonlocal reading
            reading += cards
            over.clear()

        def ended() -> None:
            nonlocal reading
            reading -= 1
            if not reading:
                over.set()

        async def walk(items: list[tuple[Any, int]]) -> None:
            """A card's windows (one_card), taken up again READ_AGAIN_S after a read that failed for as long as other cards are being read
            — what failed is passed over then. 1.155.47: at a start, a day of every card to read, that is minutes, and one failure left the
            card's nearest windows off the book until the others' last was read (before, a failure ended the pass of every card, and
            the next began at the front again)."""
            while await one_card(items):
                ended()
                try:
                    await asyncio.wait_for(over.wait(), READ_AGAIN_S)
                    return  # nobody else is being read for: the pass is over, and the next one begins here
                except asyncio.TimeoutError:
                    if self.silent():
                        return  # (nobody is answered: a pass asks for a card's first window then, once)
                finally:
                    begun(1)  # (its caller has it ended)

        async def lead(leader: str, followers: list[str]) -> None:
            await walk(per_card[leader])
            if self.listed_by_card.get(leader, 0) < per_card[leader][0][1]:
                return ended()
            begun(len(followers))  # the sentinel's window listed: the others now
            ended()

            async def follow(key: str) -> None:
                await walk(per_card[key])
                ended()
            await asyncio.gather(*(follow(k) for k in followers))
        await asyncio.gather(*(lead(leader, followers) for leader, followers in leaders.items()))
        if st.get("failed") and not st.get("answered"):
            st["stopped"] = st["stopped"] or st["failed"]  # nothing was answered: Predict's trouble, not a window's — the known windows are not asked either

    def listing_missed(self, slug: str, asked_ms: int) -> None:
        """A probe answered "not listed", asked at ``asked_ms`` (miss_ms)."""
        self.listing_miss.pop(slug, None)
        self.listing_miss[slug] = asked_ms  # (the latest last: the oldest let go past LISTING_MISS_KEPT)
        while len(self.listing_miss) > LISTING_MISS_KEPT:
            self.listing_miss.pop(next(iter(self.listing_miss)))

    def listing_found(self, rolling: Any, start: int, slug: str, market: dict, wanted: list, known_before: dict, attempts: Any, st: dict) -> None:
        """A window beyond its card's known listing read listed: how long it took, the rhythm, its levels queued ahead of the backlog."""
        entered = start - self.settings.timing(rolling.key).ahead_minutes * 60_000
        if self.awaiting.get(rolling.key) == entered and 0 <= self.now() - entered <= 600_000:
            self.listing_lags.append(self.now() - entered)  # how long after its entry Predict listed it (sprint_lead_ms)
        if self.awaiting.get(rolling.key, 0) <= entered:  # (a later window awaited — this one's answer came beside the passes — is awaited still)
            self.awaiting.pop(rolling.key, None)
        self.note_listing(rolling, start, known_before)
        self.enqueue(market, slug, wanted, attempts, st, fresh=True,  # beyond the known listing: a new one, ahead of the backlog
                     miss_ms=self.listing_miss.pop(slug, 0))

    def faulty(self, slug: str) -> bool:
        """Whether this window's reads fail on their own: others' were answered between two of its failures (read_failed)."""
        return bool(self.read_faults.get(slug, {}).get("own"))

    def silent(self) -> bool:
        """Whether nobody is answered: two reads and more of windows not known to fail on their own have failed since the last one that was
        answered — Predict's trouble, or the key's, not a window's."""
        return self.reads_unanswered >= 2

    def goes_past(self) -> bool:
        """Whether the pass that begins goes past the windows whose last read failed even while nobody is answered (passed_over): a pass
        asks for the first of them then and ends there, as every pass did — but one every READ_DOUBT_MS goes on, for only another's
        answer tells a window that fails on its own from Predict's trouble."""
        if self.now() < self.read_doubt_ms:
            return False
        self.read_doubt_ms = self.now() + READ_DOUBT_MS
        return True

    def read_answered(self, slug: str, st: dict) -> None:
        """A window's read answered, listed or not: its failures are over — and whoever fails before and after this fails on its own."""
        if self.silent():
            for fault in self.read_faults.values():
                fault["until"] = 0  # answered again: what failed meanwhile is asked for at once
        self.reads_unanswered = 0
        self.reads_answered += 1
        st["answered"] = st.get("answered", 0) + 1
        self.read_faults.pop(slug, None)

    def asked_here(self, slug: str) -> bool:
        """A pass asks a window itself: if its last read failed (True), not beside the pass as well meanwhile (apart_turns)."""
        if slug not in self.read_faults:
            return False
        self.read_faults[slug]["until"] = self.now() + SKIP_RETRY_MS
        return True

    def read_failed(self, rolling: Any, start: int, slug: str, error: BaseException | None, st: dict, probe: bool = False) -> str:
        """A window's read that failed (``error``; None: no answer within the pass's time, which a key short of requests gives as well)
        — said back for the scan's note. ``probe``: one beyond its card's known listing. 1.155.47 (the read-only audit, P2-032): it
        ended the whole pass — the card's later windows unasked, the other cards' passes cut short, no known window read again — and
        the next pass came to it first again: one window that Predict could not answer kept what was behind it off the book until it
        had begun.

        A rate limit is the key's: the pass ends there, as it did. Any other failure is noted on the window, as its own once
        another window's read has been answered since it last failed. The passes go past it then and it is asked beside them
        (passed_over, read_apart), so nothing waits for it: again READ_APART_MS after a failure at first — a listing Predict is still
        putting together is found no later than before — then after a READ_APART_SHAREth of the time it has failed for, SKIP_RETRY_MS at
        the most. While nobody is answered (silent) nothing is put off, and the passes are what they were."""
        import live
        why = "没有应答" if error is None else core.clean_error(error) or type(error).__name__
        said = f"{slug.rsplit('-', 1)[-1]}：{why}"
        if error is not None and (self.cooldown() or getattr(error, "retry_after", 0) or live.http_status(error) == 429):
            st["stopped"] = st["stopped"] or said
            self.error = f"扫描 {said}"
            return said
        now = self.now()
        fault = self.read_faults.setdefault(slug, {"own": 0, "answered": self.reads_answered, "since": now, "rolling": rolling, "start": start,
                                                   "probe": probe, "met": self.scan_no})
        if error is not None:
            if self.reads_answered > fault["answered"]:
                fault["own"] += 1
            if not fault["own"]:
                self.reads_unanswered += 1
                fault["since"] = now  # (as well Predict's trouble: no time it has failed for by itself)
        fault.update(answered=self.reads_answered, at=now, why=why, name=f"{card_words(rolling.key)} {when(start, now)}",
                     until=now + min(SKIP_RETRY_MS, max(READ_APART_MS, (now - fault["since"]) // READ_APART_SHARE)))
        if error is not None:
            if fault["own"] <= 1 and not (self.silent() and why == self.fault_why):  # (as it begins, not at every try: the status names it on — faults_line)
                self.error = f"扫描 {said}" + ("（别的场次读得到，只有这一场不行：单独重试，别的场次照常）" if fault["own"] else "")
            self.fault_why = why
        self.apart_begin()
        return said

    def faults_over(self) -> None:
        """The failures of the windows nobody asks for any more — begun, or no level of theirs wanted — let go."""
        now = self.now()
        for slug in [k for k, f in self.read_faults.items() if f["start"] <= now or now - f["at"] > 5 * SKIP_RETRY_MS]:
            del self.read_faults[slug]

    def faults_line(self) -> str:
        """/preopen's line on the windows whose reads fail on their own ("": none)."""
        own = sorted((f for f in self.read_faults.values() if f["own"]), key=lambda f: f["start"])
        if not own:
            return ""
        return (f"\n⚠️ 单独读不到的场次：{len(own)} 场（" + "；".join(f"{f['name']}：{f['why']}" for f in own[:3]) + ("；…" if len(own) > 3 else "")
                + f"）——单独重试，最长每 {SKIP_RETRY_MS // 1000} 秒一次，读到就挂；别的场次照常")

    def passed_over(self, slug: str, st: dict) -> bool:
        """Whether a pass goes past this window, its last read having failed (read_failed), and leaves it to a read beside it: always one
        that fails on its own; one that may as well be Predict's trouble not while nobody is answered — but for the pass that is to
        find out (goes_past), which goes past them all — nor, once somebody is, with as many reads beside the passes as there may
        be: the pass asks for it itself then, as every pass did."""
        fault = self.read_faults.get(slug)
        if fault is None:
            return False
        fault["met"] = self.scan_no
        if not fault["own"] and slug not in self.reads_apart and (not st["past"] if self.silent() else self.apart_full()):
            return False
        st["passed"] += 1
        if fault["own"] or not self.silent():  # (else the next one's answer is what is wanted: this one is asked for by every other pass)
            self.read_apart(slug)
        return True

    def apart_full(self) -> bool:
        """Whether half the reads a client has in flight (fast_reads) are such windows' already: the passes' own do not queue behind more."""
        return len(self.reads_apart) >= self.fast_reads() // 2

    def apart_begin(self) -> None:
        """From the first window whose read has failed on, for as long as a pass is under way (apart_turns)."""
        if self.scanning and self.read_faults and self.apart_task is None:
            self.apart_task = asyncio.create_task(self.apart_turns(), name="preopen-read-turns")

    async def apart_turns(self) -> None:
        """While a pass lasts, the windows it has come to and left to a read beside it asked as they are due again, one every READ_APART_S:
        otherwise only the next pass would — at a start, a day of every card to read, minutes on."""
        while True:
            await asyncio.sleep(READ_APART_S)
            left = [slug for slug, f in self.read_faults.items() if f["met"] == self.scan_no and slug not in self.reads_apart]
            if left and not self.scan_state["stopped"] and not self.silent():
                self.read_apart(min(left, key=lambda slug: self.read_faults[slug]["until"]))

    def read_apart(self, slug: str) -> None:
        """A window whose last read failed asked beside the passes, once it is due (read_failed): nothing waits for its answer, however
        long that takes. One that failed beyond its card's known listing is judged as probe_listings does, a known one as reread_known does."""
        fault, st = self.read_faults[slug], self.scan_state
        if slug in self.reads_apart or self.now() < fault["until"] or self.apart_full():
            return
        rolling, start, probe = fault["rolling"], fault["start"], fault["probe"]
        st["asked"] += 1

        async def ask() -> None:
            asked_ms = self.now()
            try:
                market = await self.through(self.first() if probe else self.api, lambda api: category_market(api, slug))
            except Exception as error:
                self.read_failed(rolling, start, slug, error, st, probe)
                return
            self.read_answered(slug, st)
            if probe:
                self.scanned_ms = self.now()
            if market is None:
                return self.listing_missed(slug, asked_ms) if probe else self.note_skipped(slug, SKIPPED_UNREAD)
            if not (wanted := self.wanted_levels(slug, start, self.ledger.strikes(), st, rolling.key)):
                return
            if probe:
                self.listing_found(rolling, start, slug, market, wanted, dict(self.listed_by_card), Attempts(self.ledger), st)
            else:
                self.enqueue(market, slug, wanted, Attempts(self.ledger), st)

        async def asked() -> None:
            try:
                await ask()
            except Exception as error:  # (what the answer sets going — the ledger's write as a record steps aside — as in discovery_loop)
                self.error = core.clean_error(error) or type(error).__name__
                LOG.warning("开盘前市场扫描 %s：%s", slug, self.error)
            finally:
                self.reads_apart.pop(slug, None)
        self.reads_apart[slug] = asyncio.create_task(asked(), name="preopen-read-apart")

    async def reread_known(self, known_before: dict, attempts: dict, strikes: dict, st: dict) -> None:
        """The known-listed windows with a level still to quote (a withdrawn pair's, a level the cap held back, a deeper
        level now near its start), the soonest first, DISCOVER_READS a pass: the rest the next pass. 1.155.47 (P2-032): a read that
        fails is that window's (read_failed) and the next one is asked; two in a row are Predict's, and end the pass as one did."""
        if self.fast():
            return await self.reread_known_fast(known_before, strikes, attempts, st)
        for rolling, start in window_starts(self.now(), self.owner.config, self.settings, self.windows_kept):
            if start > known_before.get(rolling.key, 0) or (self.card_holds.get(rolling.key) and start - self.now() <= CARD_HOLD_NEAR_MS):
                continue
            slug = window_slug(rolling, start)
            if self.now() - self.skipped_at.get(slug, 0) < SKIP_RETRY_MS:
                continue
            wanted = self.wanted_levels(slug, start, strikes, st, rolling.key)
            if not wanted:
                continue
            if self.passed_over(slug, st):
                continue
            if st["reads"] >= DISCOVER_READS:
                st["deferred"] += 1  # the next pass's (1.132.2: every such window was read again every poll)
                continue
            st["reads"] += 1
            st["asked"] += 1
            again = self.asked_here(slug)
            # 1.154.54: REREAD_WAIT_S at the most — this is the mode's low traffic, and the loop it holds is the one that probes the
            # listings. A read given up (still waiting for its token, or for its answer) is a GET: nothing to undo
            asked = asyncio.ensure_future(self.through(self.api, lambda api: category_market(api, slug)))
            self.rereading = True  # (the withdrawn orders' late final reads wait for it: behind_placements)
            try:
                done, _ = await asyncio.wait({asked}, timeout=REREAD_WAIT_S)
            finally:
                self.rereading = False
                if not asked.done():
                    asked.cancel()
            if not done:
                st["stopped"] = f"{slug.rsplit('-', 1)[-1]}：{REREAD_WAIT_S:g} 秒没等到（请求额度紧），下次再读"
                self.read_failed(rolling, start, slug, None, st)
                return
            try:
                market = asked.result()
            except Exception as error:
                said = self.read_failed(rolling, start, slug, error, st)
                if self.silent():
                    st["stopped"] = st["stopped"] or said
                if st["stopped"]:
                    return
                continue
            self.read_answered(slug, st)
            if market is None:  # a window known listed answers 404: not asked again for a minute
                self.skipped[slug], self.skipped_at[slug] = SKIPPED_UNREAD, self.now()
                continue
            if not again or (wanted := self.wanted_levels(slug, start, strikes, st, rolling.key)):  # (asked beside the passes too: not queued twice)
                self.enqueue(market, slug, wanted, attempts, st)

    async def reread_known_fast(self, known_before: dict, strikes: dict, attempts: dict, st: dict) -> None:
        """reread_known where the reads have a pace of thousands a minute (1.154.60): as many windows a pass as a share of that
        pace gives (reread_batch), FAST_REREAD_SIDE of them asked at a time — eight a pass, one after the other, were 96
        windows a minute: a day's 1,400 took a quarter of an hour to come back into the queue however fast the orders went.
        The same windows in the same order, each judged as reread_known judges it; a group that has no answer in
        REREAD_WAIT_S ends the pass as there (what was answered before it is queued). 1.155.47 (P2-032): a read that fails is
        that window's own affair (read_failed) while another of its group is answered; none answered ends the pass."""
        todo: list[tuple[Any, int, str, list]] = []
        batch = self.reread_batch()
        for rolling, start in window_starts(self.now(), self.owner.config, self.settings, self.windows_kept):
            if start > known_before.get(rolling.key, 0) or (self.card_holds.get(rolling.key) and start - self.now() <= CARD_HOLD_NEAR_MS):
                continue
            slug = window_slug(rolling, start)
            if self.now() - self.skipped_at.get(slug, 0) < SKIP_RETRY_MS:
                continue
            wanted = self.wanted_levels(slug, start, strikes, st, rolling.key)
            if not wanted:
                continue
            if self.passed_over(slug, st):
                continue
            if len(todo) >= batch:
                st["deferred"] += 1
                continue
            todo.append((rolling, start, slug, wanted))
        for at in range(0, len(todo), FAST_REREAD_SIDE):
            group = todo[at:at + FAST_REREAD_SIDE]
            asked = [asyncio.ensure_future(self.through(self.api, lambda api, slug=slug: category_market(api, slug))) for _, _, slug, _ in group]
            st["reads"] += len(group)
            st["asked"] += len(group)
            again = {slug for _, _, slug, _ in group if self.asked_here(slug)}
            self.rereading = True
            try:
                await asyncio.wait(asked, timeout=REREAD_WAIT_S)
            finally:
                self.rereading = False
                for task in asked:
                    if not task.done():
                        task.cancel()
            answered, failed = False, ""
            for (rolling, start, slug, wanted), task in zip(group, asked):
                if not task.done() or task.cancelled():
                    st["stopped"] = st["stopped"] or f"{slug.rsplit('-', 1)[-1]}：{REREAD_WAIT_S:g} 秒没等到（请求额度紧），下次再读"
                    self.read_failed(rolling, start, slug, None, st)
                    continue
                if (error := task.exception()) is not None:
                    said = self.read_failed(rolling, start, slug, error, st)
                    failed = failed or said
                    continue
                answered = True
                self.read_answered(slug, st)
                market = task.result()
                if market is None:  # a window known listed answers 404: not asked again for a minute
                    self.skipped[slug], self.skipped_at[slug] = SKIPPED_UNREAD, self.now()
                    continue
                if slug not in again or (wanted := self.wanted_levels(slug, start, strikes, st, rolling.key)):  # (asked beside the passes too: not queued twice)
                    self.enqueue(market, slug, wanted, attempts, st)
            if failed and not answered:
                st["stopped"] = st["stopped"] or failed
            if st["stopped"]:
                return

    def note_listing(self, rolling: Any, start: int, known_before: dict) -> None:
        """A window read listed: the card's listing horizon, and — a new listing beyond the known — the rhythm's anchor
        (poll_wait polls fast a cycle on) and how far it came from the expected moment (the status: listing_deltas)."""
        self.listed_until_ms = max(self.listed_until_ms, start)
        if known_before.get(rolling.key) and start > known_before[rolling.key]:
            if self.listed_at.get(rolling.key):
                off = self.now() - (self.listed_at[rolling.key] + rolling.cycle_ms)
                if off < rolling.cycle_ms:  # 1.155.48: not one a whole cycle or more behind — the card's windows were not looked for meanwhile
                    self.listing_deltas.append(off)  # (PREOPEN_OFF_HOURS, a weekend): the first after six hours off read 最晚 +21596 秒
            self.listed_at[rolling.key] = self.now()
        self.listed_by_card[rolling.key] = max(self.listed_by_card.get(rolling.key, 0), start)

    def enqueue(self, market: dict, slug: str, wanted: list, attempts: dict, st: dict, fresh: bool = False, miss_ms: int = 0) -> None:
        """A listed window judged (candidate) and its wanted levels queued at once, the details just read carried along
        (placed on, not read again: MARKET_FRESH_MS); a window that is no candidate is noted (skipped). ``fresh``: found at its
        listing (probe_listings) — queued ahead of the backlog (queue_rank, 1.154.8); ``miss_ms`` (1.154.90): when the last
        probe that found it not listed yet went out (0: none kept) — its records keep it."""
        self.category_full = market.get("_from") == "category"
        if str(market.get("id") or "").isdigit():
            self.id_top = max(self.id_top, int(market["id"]))  # 1.154.93: the sniffer reads above it
        if market.get("id") is not None:
            self.keep_details(str(market["id"]), market)
        c = candidate(market, self.now(), self.owner.config, self.settings)
        if c is None:
            why = candidate_problem(market, self.now(), self.owner.config, self.settings)
            if why == core.PROTOCOL_WORDS:
                self.protocol_skipped(slug)  # 1.155.36 (note_skipped as well)
            else:
                self.note_skipped(slug, why)
            return
        self.skipped.pop(slug, None)  # 1.155.51: hung after all (when it was last asked, skipped_at, stays): the status named it for days
        card, start = str(c.get("key") or ""), int(c.get("start_ms") or 0)
        # 1.155.57 (an outside audit, 12-30: P2-02): the levels were judged before the round's details were read. Its card's loss line raised in
        # that moment took it off half, and the half was quoted with no word of it on the record: never made whole again (half_over)
        now_levels = self.round_levels(slug, card, start)
        if any(now_levels.get(level) != (price, shares) for _, level, price, shares in wanted):
            wanted = self.wanted_levels(slug, start, self.ledger.strikes(), st, card)
        # the withdrawn pairs' records step aside: their levels are quoted again (place_pair: a new salt) — the record and the
        # attempt: one key each. 1.154.42: a window's levels in one transaction (Ledger.rename_many), not a commit a level
        aside = [(key, f"{key}@{int(self.ledger.rows[key].get('attempt') or 0)}") for key, _, _, _ in wanted if key in self.ledger.rows]
        # 1.155.54: ...and what their records are to say of a halving, read before those step aside: its card on half (``trip``: since when), the
        # level's whole shares for one quoted at half of them (``half``), its round quoted by a ladder of its own (``own``: own_left)
        own = bool(self.frozen) and self.frozen_window(slug)
        trip = self.card_half[card][2] if self.half_of(card, start) is not None else 0
        whole = {key: self.whole_shares(slug, card, level, D(str(price)), D(str(shares))) for key, level, price, shares in wanted if trip}
        self.move(aside)
        self.requoted += len(aside)
        if aside:
            self.requoted_windows.add(slug)
        for key, level, price, shares in wanted:
            self.queued.add(key)
            st["found"] += 1
            item = {**c, "slug": key, "window": slug, "level": level, "price": str(price), "shares": str(shares),
                    "attempt": attempts.get(key, 0), "market": market, "read_ms": self.now(), "fresh": fresh, "miss_ms": miss_ms,
                    **({"trip": trip} if trip else {}), **({"half": f"{whole[key]:f}"} if whole.get(key, D(0)) > D(str(shares)) else {}),
                    **({"own": True} if own else {})}
            if fresh and level:  # 1.154.94: a listing's deeper level on the side a moment — every card's first level goes out alone
                item["deep_wait"] = True
                self.parked[key] = (self.now() + FRESH_DEEP_WAIT_MS, item)
                continue
            self.queue.put_nowait((queue_rank(item), key, item))

    def keep_details(self, market_id: str, market: dict) -> None:
        """A window's details as just read (place_pair reuses them for its other levels); the ones past MARKET_REUSE_MS let go."""
        now = self.now()
        self.details[market_id] = (now, market)
        if len(self.details) > 2000:
            self.details = {k: v for k, v in self.details.items() if now - v[0] <= MARKET_REUSE_MS}

    async def refresh_active(self) -> None:
        """An active window's market, read again every REFRESH_MS (REFRESH_FAR_MS while its start is more than an hour
        away): when matching comes on (note_open), and a market no longer registered or open for orders has its pair
        withdrawn."""
        every = lambda p: REFRESH_MS if p["start_ms"] - self.now() <= 3_600_000 else REFRESH_FAR_MS
        # (1.154.27: over the records not accounted — Ledger.pending: an active one is always among them — not every record)
        due = sorted((p for p in self.ledger.pending() if p["phase"] == "active" and self.now() - int(p.get("meta_ms") or 0) >= every(p)),
                     key=lambda p: int(p.get("meta_ms") or 0))  # the longest unread first; a burst of due windows is spread over iterations
        batch: dict[str, list[dict]] = {}  # market id -> its due records: one read a window, whatever its levels (1.136.1: four levels were four reads)
        # 1.155.41: the windows within the hour of their start first (the longest unread of them first), REFRESH_FAR_SHARE of a
        # pass's reads kept for the others. With a day of every card resting (2,500 windows) the far ones alone ask for more
        # reads than a pass makes: every window was always due, and "the longest unread first" brought near and far round
        # alike — each read every 25 minutes, a window in its last hour two or three times where REFRESH_MS says every 30 s,
        # the last of them twelve minutes before its start. A market taken off for orders was seen, and its pair withdrawn,
        # that much later. The same reads (138,000 a day): the near ones now every minute and a half, the far every hour and a half
        hour = self.now() + 3_600_000
        near, far = [p for p in due if p["start_ms"] <= hour], [p for p in due if p["start_ms"] > hour]
        far_first: list[str] = []  # the far windows' share of this pass: as many markets as there are, REFRESH_FAR_SHARE at most
        for pair in far:
            if (key := str(pair["market_id"])) not in far_first:
                far_first.append(key)
                if len(far_first) >= REFRESH_FAR_SHARE:
                    break
        for pairs, most in ((near, REFRESH_BATCH - len(far_first)), (far, REFRESH_BATCH)):
            for pair in pairs:
                key = str(pair["market_id"])
                if key in batch or len(batch) < most:
                    batch.setdefault(key, []).append(pair)
        gate = asyncio.Semaphore(3)

        async def one(pairs: list[dict]) -> None:
            async with gate:
                for pair in pairs:
                    pair["meta_ms"] = self.now()
                market = {**(await self.through(self.api, lambda api: api.market(pairs[0]["market_id"]))), "categorySlug": pairs[0].get("window") or window_of(pairs[0])}
                self.note_open(market)
                status, trading = str(market.get("status") or "").upper(), str(market.get("tradingStatus") or "").upper()
                # 1.155.18 (the sixth outside audit, P2-06): the pairs still active once the read is in — another pass may have taken one
                # meanwhile (its cancel time, a card's hold, an operator's stop; even closed it), or be placing it again. cancel_many
                # wrote "closing" and this reason over each: a closed pair opened again, a free withdrawal made the window's own
                # failure (counts_against). One being placed is the placement's (place_pair withdraws what it must); the next read takes it
                pairs = [p for p in pairs if p["phase"] == "active" and p["slug"] not in self.placing]
                if pairs and (status != "REGISTERED" or trading not in {"OPEN", "MATCHING_NOT_ENABLED"}):
                    await self.cancel_many(pairs, f"市场状态 {status or '?'} / {trading or '?'}")
                # 1.154.42: nothing is saved for the read itself. What it leaves on a record is meta_ms — when the market was last
                # read: pacing, as checked_ms is (monitor_pair, Audit PRE-MONITOR-SAVES) — in the same dicts the ledger holds, so
                # the next round is paced from memory; after a restart an older figure makes the window due a little sooner.
                # 1.154.27 made it one transaction a market (seven a window before); it was still a commit — a wait for the disk
                # (synchronous=FULL), on the event loop — for each of the eight markets read every five seconds: 1.6 a second,
                # 138,000 a day, more than half of every commit this mode made. A market first seen OPEN is saved by note_open,
                # one no longer open for orders by cancel_many: both as before.
        for error in await asyncio.gather(*(one(ps) for ps in batch.values()), return_exceptions=True):
            if isinstance(error, BaseException):
                raise error

    def protocol_line(self) -> str:
        """/preopen's 新协议 line (1.155.36): the listed windows this mode passed over for Predict's new protocol, by card — or that none were."""
        if getattr(self.settings, "predict_protocol", False):  # 1.155.38: PREOPEN_PREDICT_PROTOCOL on — its windows quoted under /v2
            mine = [p for p in self.ledger.rows.values() if pair_v2(p)]
            if not mine:
                return "\n新协议：开（新协议的场次也挂，下单撤单走 /v2）：还没挂过新协议的场次"
            resting = sum(1 for p in mine if p.get("phase") == "active")
            return f"\n新协议：开（新协议的场次也挂，下单撤单走 /v2）：记录里 {len(mine)} 档，挂着 {resting} 档"
        mine = core.protocol_skips("预挂")
        if not mine:
            return "\n新协议：还没碰到走 Predict 新协议的场次（控制台“新协议的场次也挂”关着：碰到会跳过不挂，并私聊提醒一次）"
        return ("\n⚠️ 新协议：" + "、".join(f"{name} {n} 场" for name, n in mine[:6]) + ("等" if len(mine) > 6 else "")
                + " 走 Predict 的新协议，没挂（控制台“新协议的场次也挂”关着；旧协议的场次照常挂）")

    def protocol_skipped(self, slug: str) -> None:
        """1.155.36: a listed window on Predict's new protocol — not placed (note_skipped), counted by its series (core.protocol_skip: /preopen's
        and /diag's 新协议 line, and the owner's notice the first time its series is seen: LiveBot.live_protocol_note)."""
        self.note_skipped(slug, core.PROTOCOL_WORDS)
        core.protocol_skip(slug, "预挂", self.now())

    def note_skipped(self, slug: str, why: str) -> None:
        """A listed window not placed, and why (the status's 没挂的已发布场次; asked again SKIP_RETRY_MS on). 1.155.18 (the sixth outside audit,
        P2-16): past SKIPPED_KEEP the oldest half let go — every listing passed over was kept for good on a process up for weeks."""
        self.skipped[slug], self.skipped_at[slug] = why, self.now()
        if len(self.skipped_at) > SKIPPED_KEEP:
            for old in list(self.skipped_at)[:len(self.skipped_at) - SKIPPED_KEEP // 2]:
                self.skipped.pop(old, None)
                self.skipped_at.pop(old, None)

    def skipped_line(self) -> str:
        """The status's 没挂的已发布场次: the three latest reasons, each once, with the latest windows it holds for (1.155.51: the three latest
        windows, each by the digits of its start and with the whole reason — on the new protocol the same long sentence three times; and the
        windows of the last days, long begun, were named and counted with those still to come, one with an order resting too)."""
        now, by, named = self.now(), {}, {}
        for slug in sorted(reversed(self.skipped), key=lambda s: -self.skipped_at.get(s, 0)):
            card, start = next(((c, at) for c in core.preopen_cards() if (at := c.start_of(slug)) is not None), (None, 0))
            if card is not None and start <= now:
                del self.skipped[slug]
            elif not any(row["phase"] == "active" for row in self.ledger.window_rows(slug)) and ((why := self.skipped[slug]) in by or len(by) < 3):
                by.setdefault(why, []).append(slug)
                named[slug] = f"{card.key} {when(start, now)}" if card is not None else slug
        return ("\n没挂的已发布场次：" + "；".join("、".join(named[s] for s in slugs[:3]) + (f" 等 {len(slugs)} 场" if len(slugs) > 3 else "") + f"：{why}"
                                         for why, slugs in by.items())) if by else ""

    async def place_pair(self, c: dict) -> str:
        """The pair for a queued candidate: "" when done with it (placed, refused, or not this window's any more), "held"
        when a hold (a stale snapshot, the cooldown, the pause) or the budget keeps it back — nothing read then: the worker
        parks it and tries again HOLD_RETRY_MS on."""
        import live
        if c["slug"] in self.ledger.rows:
            return ""
        if self.line_holds(c):
            # 1.155.24: its card's own loss line tripped while it waited here — dropped unread (found again once the stop lifts: wanted_levels;
            # 1.155.54: or at half its size, and at the whole once that is lifted)
            return ""
        if c.get("own") and not self.frozen_window(str(c.get("window") or window_of(c))):
            return ""  # 1.155.54: its round is the settings' by now (own_left: a pause has withdrawn the rest of it meanwhile)
        if self.hold() or (self.card_holds.get(str(c.get("key") or "")) and int(c.get("start_ms") or 0) - self.now() <= CARD_HOLD_NEAR_MS):
            return "held"
        first = self.settings.levels_for(str(c.get("key") or ""))[0]  # (a candidate with no level's figures: its card's first level — 1.154.37)
        price, shares = D(str(c.get("price") or first[0])), D(str(c.get("shares") or first[1]))  # the level's (PREOPEN_LEVELS)
        side_usd, pair_usd = float(price * shares), 2 * float(price * shares)
        if why := self.budget_problem(pair_usd, side_usd):
            self.error = why
            return "held"
        if why := self.room_problem(c, pair_usd):  # 1.154.83: PREOPEN_BALANCE_CAP — parked BALANCE_RETRY_MS (placement_worker)
            self.room_held[c["slug"]] = (self.now(), why, str(c.get("name") or c["slug"]))
            return "balance"
        # Fresh details are authoritative, not a stale listing page or model card — the discovery's own read, when seconds old (MARKET_FRESH_MS)
        fresh = c.get("market") if c.get("market") and self.now() - int(c.get("read_ms") or 0) <= MARKET_FRESH_MS else None
        if fresh is None:  # 1.154.2: the window's details as last read for any of its levels, when recent enough for its distance to the start
            read_ms, kept = self.details.get(str(c["market_id"]), (0, None))
            ttl = MARKET_FRESH_MS if int(c.get("start_ms") or 0) - self.now() <= REUSE_NEAR_MS else MARKET_REUSE_MS
            fresh = kept if kept is not None and self.now() - read_ms <= ttl else None
        home = self.first() if c.get("fresh") else self.api  # 1.154.21: a fresh listing's requests ahead of the mode's low traffic on its key
        if fresh is None:
            fresh = await self.details_read(home, str(c["market_id"]))
        market = {**fresh, "categorySlug": c.get("window", c["slug"])}  # the window the category named: the details' own slug may differ
        current = candidate(market, self.now(), self.owner.config, self.settings)
        if current is None or current["slug"] != c.get("window", c["slug"]):
            if protocol_problem(market, self.settings) == core.PROTOCOL_WORDS:  # 1.155.36: its category moved to Predict's new protocol while it waited here (1.155.38: with the switch off)
                self.protocol_skipped(str(c.get("window", c["slug"])))
            return ""
        info = live.parse_market(market, self.owner.config.predict_fee_bps)
        outcomes = [live.outcome_for_side("updown", side, info.outcomes) for side in ("up", "down")]
        if any(outcome is None or assumed for outcome, assumed in outcomes):
            raise core.RemoteError("开盘前市场的涨跌代币无法确认")
        if outcomes[0][0]["token"] == outcomes[1][0]["token"]:
            raise core.RemoteError("涨跌结果指向相同代币")
        # 1.155.38: a window of Predict's new protocol (candidate let it through: PREOPEN_PREDICT_PROTOCOL on) — its orders signed for the
        # one Exchange of that protocol (its own USDT allowance), sent under /v2, the record marked so (pair_v2) for every read and removal
        v2 = core.protocol_of(market) == core.PREDICT_PROTOCOL
        decimals = int(market.get("decimalPrecision") if market.get("decimalPrecision") is not None else 2) if v2 else 2
        exchange = "PREDICT_EXCHANGE" if v2 else live.exchange_key(info.neg_risk, info.yield_bearing)
        need, cached = live.to_wei(pair_usd), self.allowance_cache.get(exchange)
        if cached is None or self.now() - cached[0] > ALLOWANCE_STALE_MS or not cached[1] >= need:
            cached = await self.allowance_read(exchange)  # none kept, kept too long, or short of this pair: the chain's word first
        elif self.now() - cached[0] > ALLOWANCE_MS:
            self.allowance_refresh(exchange)  # 1.155.32: kept and enough — placed on it now, a fresh one read beside (not waited for)
        if not cached[1] >= need:
            raise core.RemoteError("开盘前双边挂单授权额度不足")
        await home.ensure_auth()  # 1.154.33 (CR-10): the client the orders go out on (first_api for a fresh listing), before the lock — not self.api's alone
        async with self.account_lock:
            # Only one coroutine reserves a pair at a time; reservations are saved
            # before the lock is released, including orders not visible on REST yet.
            if c["slug"] in self.ledger.rows:
                return ""
            if self.hold():
                return "held"
            if why := self.budget_problem(pair_usd, side_usd):
                self.error = why
                return "held"
            if why := self.room_problem(c, pair_usd):  # 1.154.83: again under the lock — another level of the market may have gone out meanwhile
                self.room_held[c["slug"]] = (self.now(), why, str(c.get("name") or c["slug"]))
                return "balance"
            self.room_held.pop(c["slug"], None)
            amounts = (live.predict_limit_amounts(True, live.to_wei(price), live.to_wei(shares), decimals) if v2
                       else live.limit_amounts(True, live.to_wei(price), live.to_wei(shares)))
            # 1.155.56: an attempt whose very orders a record holds already is passed over. A level moved to another place in the ladder
            # (relevel) takes its record from its old key; withdrawn there, and the ladder put back, it was quoted at the old key as that
            # key's first attempt once more — the same salt, the same hashes: taken for the withdrawn pair's (before_send), it was never
            # sent, at every pass again to the round's start
            for attempt in range(int(c.get("attempt") or 0), int(c.get("attempt") or 0) + SALT_TRIES):
                orders = {}
                for side, (outcome, _) in zip(("up", "down"), outcomes):
                    identity = (f"preopen-v2|{self.owner.config.live_chain}|{self.owner.live.wallet.maker.lower()}|{current['market_id']}|"
                                f"{outcome['token']}|{current['expires']}|{price}|{shares}"
                                + (f"|L{c['level']}" if c.get("level") else "")      # a deeper level: its own salt, whatever price the first level moves to
                                + (f"|{attempt}" if attempt else ""))  # a window quoted again: a new salt, the first attempt's unchanged
                    salt = int.from_bytes(hashlib.sha256(identity.encode()).digest()[:8], "big") % live.MAX_SALT
                    if v2:
                        # (its expiry judged on this mode's clock: Predict takes 2 minutes to 30 days — the entry cut-off keeps 125 s and more)
                        signed = live.build_predict_order(self.owner.live.wallet, outcome["token"], amounts["maker"], amounts["taker"], current["expires"],
                                                          salt=salt, now_s=self.now() / 1000)
                        digest, signature = self.owner.live.wallet.sign_predict_order(signed)
                        body = live.predict_post_only(signed, signature, digest, amounts["price"])
                    else:
                        signed = live.build_order(self.owner.live.wallet, outcome["token"], amounts["maker"], amounts["taker"], info.fee_bps, current["expires"], salt=salt)
                        digest, signature = self.owner.live.wallet.sign_order(signed, info.neg_risk, info.yield_bearing)
                        body = {"data": {"order": {**signed, "signature": signature, "hash": digest},
                                         "strategy": "LIMIT", "pricePerShare": str(amounts["price_per_share"]),
                                         "isPostOnly": True, "selfTradePrevention": "CANCEL_TAKER"}}
                    orders[side] = {"hash": digest.lower(), "id": "", "state": "prepared", "filled": 0.0, "index_set": int(outcome.get("index_set") or 0),
                                    "body": body, **({"fee_bps": info.fee_bps} if v2 else {})}  # (1.155.38: /v2 signs no fee — the rebate estimate's rate kept here)
                if not any(o["hash"] in self.ledger.known()[1] for o in orders.values()):
                    break
            pair = {**current, "slug": c["slug"], "window": current["slug"], "level": int(c.get("level") or 0),  # the record's key: the window's slug, #<level> for a deeper level
                    "attempt": attempt, "price": str(price), "shares": str(shares),
                    "phase": "active", "orders": orders, "created_ms": self.now(), "tries": 0, "retry_ms": 0,
                    "open_seen_ms": self.now() if str(market.get("tradingStatus") or "").upper() == "OPEN" else 0,
                    "seen_ms": int(c.get("read_ms") or 0),  # when the discovery read it listed (the 发现→挂上 of the status)
                    **({"protocol": core.PREDICT_PROTOCOL} if v2 else {}),  # 1.155.38 (pair_v2)
                    # 1.155.54: its card on half since then; at half its level's shares (whole_quote); by the ladder of its round's own (own_left)
                    **{mark: c[mark] for mark in ("trip", "half", "own") if c.get(mark)}}
            self.small = self.small or bool(pair.get("half"))
            if not pair.get("own"):
                self.halved_rounds.pop(current["slug"], None)  # (the settings' again, all of it: judged by their half — to_halve)
            else:
                ladder, level = self.settings.levels_for(str(pair.get("key") or "")), pair["level"]
                self.frozen.setdefault(current["slug"], set()).add(str(pair["slug"]))
                if level >= len(ladder) or whole_quote(pair) != (float(ladder[level][0]), float(ladder[level][1])):
                    self.kept[str(pair["slug"])] = ("ladder", pair["created_ms"])  # (as a start would find it: adopt)
            missed = int(c.get("miss_ms") or 0)
            if c.get("fresh") and missed and 0 <= int(c.get("read_ms") or 0) - missed <= FRESH_GAP_MS:
                # 1.154.90: found at its listing (a probe found it not listed yet a moment before) — the moments around it kept, its
                # book read once it rests (look_queue)
                pair.update(fresh=True, miss_ms=missed)
                if listed := created_ms(market):
                    pair["listed_ms"] = listed
                if (sniff := self.sniffed.get(str(current["market_id"]))) is not None:
                    pair["sniff"] = copy.deepcopy(sniff)  # 1.154.93: read by its id before the category answered
            if not getattr(self.settings, "balance_cap", True):
                pair["cap_off"] = True  # 1.154.83: placed with PREOPEN_BALANCE_CAP off — a refusal past the balance counts (counts_against)
            # 1.154.42: among the records from here (Ledger.hold: the gates below find it by its hashes, its money is reserved),
            # written once those gates have judged it — one commit before the orders go out where there were two (the pair
            # as prepared, then again as placing a few lines on: each a wait for the disk, on the event loop, in front of both
            # requests). No other task runs between here and that save: nothing awaits
            self.ledger.hold(pair)
        sides: list[str] = []
        try:
            for side in ("up", "down"):
                if why := self.before_send(pair["orders"][side]["body"]):
                    pair["orders"][side].update(state="not_sent", error=why)
                    pair["phase"] = "closing"
                    sides = []  # a pair refused in part sends nothing: the side that passed stays prepared (never sent)
                    break
                sides.append(side)
            for side in sides:
                pair["orders"][side]["state"] = "placing"
        finally:
            try:
                self.ledger.save(pair)  # both hashes durable before either POST (and whatever a gate that failed left: a record held is a record saved)
            except BaseException as error:
                # 1.154.72 (an outside audit, P1-6): not written (a disk error) — and nothing sent: out of the records again, its
                # money no longer reserved, and the worker's retry (ERROR_RETRY_MS) places the window afresh
                self.ledger.unhold(pair["slug"])
                if isinstance(error, (sqlite3.Error, OSError)):
                    self.wrote(error)  # (1.155.43: the pairs after it wait until the file takes a write again: hold)
                raise

        async def send(side: str) -> None:
            order = pair["orders"][side]
            try:
                # 1.154.21: on the mode's key when it has a token now, else on the rule taker's idle one (through: that key's
                # refusal — unprocessed — sends the order on the mode's own; the signed order is the same on either)
                result = await self.through(home, lambda api: (api.create_predict_order if pair_v2(pair) else api.create_order)(order["body"]),
                                            first=bool(c.get("fresh")) and not c.get("level"), trade=True)  # (1.155.38: POST /v2/orders for a Predict-protocol window)
                order.update(id=result["order_id"], api_hash=str(result.get("hash") or "").lower())
                if order["state"] == "placing":  # (1.154.76, P0-4: an order another pass found by its hash and removed meanwhile stays removed)
                    order["state"] = "open"
                self.placed_at.append((self.now(), pair["window"]))  # 1.154.57: one more order on the book (speed_line)
            except NotSent as error:
                order.update(state="not_sent", error=core.clean_error(error))
                pair["phase"] = "closing"
            except Exception as error:
                text = core.clean_error(error) or type(error).__name__
                status = live.http_status(error)
                definite = isinstance(error, live.OrderRejected) or live.refused_status(status)  # (1.154.76: not a 408, P2-1)
                if order["state"] != "placing" or order.get("id"):
                    # 1.155.18 (the sixth outside audit, P2-06): another pass found this order by its hash while the request was out
                    # (an operator's stop, a card's hold: cancel_pair) and settled it — removed, filled, final, perhaps its pair
                    # accounted. The answer that failed knows less than that pass did: written over with "unknown", a settled order
                    # was taken for one that may rest (its money held, a pair accounted with an order "on the book" — Ledger.unsure
                    # three days), as the success branch above already kept it (1.154.76, P0-4)
                    LOG.warning("开盘前预挂 %s %s：下单应答出错（%s），这张单已被另一路核对为 %s，按那边的结果", pair["slug"], side, text, order["state"])
                    pair["phase"] = "closing"
                elif status == 429 or "限流冷却中" in text:
                    # the rate limiter refused the request before it was processed (429), or the shared cooldown kept it in: not placed
                    order.update(state="rejected" if status == 429 else "not_sent", error=text, limited=True)
                elif definite and status != 409 and not any(w in text.lower() for w in DUPLICATE_WORDS):
                    # Predict refused it (a post-only order that would cross, an invalid field): nothing was placed, nothing
                    # to reserve or reconcile (the first revision kept such an order "unknown", and its money, for good)
                    # 1.154.26 (the audit of 11-18, 3): ...but not a bare 409 Conflict — Predict, or a gateway before it, holding
                    # that hash (the model trader's reading since 1.150.0): unknown below, its hash and its money kept
                    order.update(state="rejected", error=text)
                    pair["refused_ms"] = self.now()  # (1.154.65: quoted again REFUSED_RETRY_MS on, supersedable)
                else:
                    # A timeout, malformed answer or duplicate response does not prove
                    # no order exists. Keep its hash and full reservation; do not retry.
                    order.update(state="unknown", error=text)
                pair["phase"] = "closing"
            drop_signature(order)  # 1.154.33 (an outside review, R24): through() is through — the request is never sent again (not before: a refusal on the borrowed key sends this same body on the mode's own)
            # 1.154.42: the moment the pair was placed goes with the save of its last answer — it had a commit of its own right
            # after (the fifth of a pair's; three now)
            if all(pair["orders"][s]["state"] != "placing" for s in sides) and any(o["state"] == "open" for o in pair["orders"].values()):
                pair["placed_ms"] = self.now()
                if pair["phase"] == "active":  # (both sides confirmed: the level rests, and Predict may invalidate it there)
                    self.note_placed(pair)  # 1.154.82: refusal_line's control
                    if pair.get("fresh"):
                        self.queue_soon(pair)  # 1.154.90: its book read once, what stood ahead of it kept on the record
            self.keep(pair)
        if sides:
            await asyncio.gather(*(send(side) for side in sides))  # 1.131.0: side by side — the second side no longer waits a round trip
        if all(o["state"] in {"prepared", "not_sent"} or o.get("limited") for o in pair["orders"].values()) and not pair.get("reason"):
            # nothing of the pair was ever placed (a gate or the rate limiter refused the first request): no record, so a
            # later poll places the window afresh — hold() keeps it back while the reason lasts. 1.154.85 (an outside audit,
            # 11-28): not one another pass began to withdraw while its requests waited their turn (its reason: cancel_many,
            # cancel_pair — a card's hold, an operator's stop, its market's status; their gate then refused them). That pass
            # may hold the record still (a reconcile waiting behind a big withdrawal's) and saves it when it gets there:
            # deleted, and the window placed again under its key meanwhile, that save wrote the old record over the new
            # pair's, in memory and in the file — the new orders rested on Predict with nothing to withdraw them at their
            # cancel time, their money not reserved. Kept, it is closed and released below (nothing of it went out) and the
            # window quoted again under a new attempt (supersedable; a free withdrawal is no strike)
            why = next((o["error"] for o in pair["orders"].values() if o.get("error")), "")  # (1.155.43: a delete the file refuses says its own)
            if not why or why != self.stop_words:
                self.error = why  # (1.155.50: not the owner's own pause or a loss line — the state's own words, gone with it; this stayed after a resume)
            self.drop(pair["slug"])
            LOG.warning("开盘前预挂 %s 没有发出：%s", pair["slug"], why)
            return ""
        # 1.155.27 (the seventh outside audit, A6): its card's own loss line tripped during the two POSTs (check_card_stops) — withdrawn
        # here as an operator's stop is, free; it waited for the cancellation loop's next pass, behind a long withdrawal's batches
        card_stop = self.line_holds(pair, resting=True)
        if pair["phase"] != "active" or self.now() >= pair["cancel_ms"] or self.withdrawing() or card_stop:
            if pair["phase"] == "active":
                # Audit PRE-PAUSE-STRIKES: still active = both sides confirmed (an unconfirmed side made it "closing" in send,
                # and that still counts): withdrawn here only for its cancel time or an operator's stop that came during the
                # two POSTs, which the cancellation loop withdraws free ("到时撤单或真实交易暂停") — not the window's failure
                pair["free"] = True
                if card_stop:
                    self.note_halved([pair])  # (1.155.54: a stopped card's is not)
            if pair["slug"] in self.cancelling:
                pair["recancel"] = True  # 1.154.76 (P0-4): another pass is withdrawing it now — once more the moment it ends (cancel_pair)
            await self.cancel_pair(pair, card_stop if card_stop and pair["phase"] == "active" else "单边未确认或已到撤单时间")
        LOG.info("开盘前预挂 %s：%s", pair["slug"], {s: o["state"] for s, o in pair["orders"].items()})
        return ""

    async def allowance_read(self, exchange: str) -> tuple[int, int]:
        """(when, the allowance in wei) for ``exchange`` read anew and kept (allowance_cache) — one chain read however many placements
        find the kept one out of date at once. 1.155.18 (the sixth outside audit, P2-13): each placement read its own; a burst of a
        listing's levels (the fast lane's workers, twenty at a time) past the minute sent as many RPC calls together, onto the
        threads the Telegram sends and the stops' writes share. A read that fails fails each of them, as each one's own did."""
        pending = self.allowance_reads.get(exchange)
        if pending is None or pending.done():
            async def read() -> tuple[int, int]:
                try:
                    got = (self.now(), int(await self.owner.live.chain.allowance(exchange)))
                    self.allowance_cache[exchange] = got
                    self.allowance_notes.pop(exchange, None)  # 1.155.32: read — whatever a read beside that failed said of it goes
                    return got
                finally:
                    self.allowance_reads.pop(exchange, None)
            pending = self.allowance_reads[exchange] = asyncio.ensure_future(read())
        return await asyncio.shield(pending)  # (a placement cancelled meanwhile leaves the read to the others)

    def allowance_refresh(self, exchange: str) -> None:
        """1.155.32: ``exchange``'s allowance read again and not waited for — place_pair placed on the kept reading (ALLOWANCE_STALE_MS).
        Nothing begun while a read of it is under way (allowance_read's own: a placement that must wait joins that one); ended with the
        mode (allowance_tasks). One that fails leaves the kept reading as it is, says so in /preopen (allowance_notes, until a read of it
        succeeds) and the log, and the next placement past ALLOWANCE_MS tries again."""
        pending = self.allowance_reads.get(exchange)
        if pending is not None and not pending.done():
            return
        task = asyncio.ensure_future(self.allowance_read(exchange))
        self.allowance_tasks.add(task)

        def done(read: asyncio.Future) -> None:
            self.allowance_tasks.discard(read)
            if read.cancelled() or read.exception() is None:
                return  # (read: allowance_read itself took the word back)
            error = read.exception()
            why = core.clean_error(error) or type(error).__name__
            kept = self.allowance_cache.get(exchange)  # (there: a read beside is begun only to keep one fresh)
            age = f"{max(0, self.now() - kept[0]) // 60_000} 分钟前" if kept else "之前"
            self.allowance_notes[exchange] = (f"授权额度：{core.stamp(self.now())} 后台重读没成（{why}），先按 {age}读到的挂；"
                                              f"超过 {ALLOWANCE_STALE_MS // 60_000} 分钟还没读成，挂单前就停下来等链上读数")
            LOG.warning("开盘前授权额度后台重读没成（%s）：%s；先按 %s读到的挂", exchange, why, age)
        task.add_done_callback(done)

    @property
    def allowance_note(self) -> str:
        """/preopen's word on the allowance (1.155.32): each exchange's last read beside that failed, a line each; "" none."""
        return "\n".join(self.allowance_notes.values())

    def apply_fill(self, order: dict, row: dict, pair: dict) -> None:
        # Fixed shares are the actual signed shares — the pair's own (a pair from older settings keeps its size), not an estimated count.
        amount, filled = D(str(row.get("amount") or "0")), D(str(row.get("amountFilled") or row.get("filled") or "0"))  # the fill field as live.order_fill reads it
        if filled <= 0 and str(row.get("status") or "").upper() in FILLED_STATUSES:
            filled = amount  # a record that says filled without the amount: the whole order, by its own word (not a zero-fill end: the other side stays)
        if amount <= 0 or filled < 0 or filled > amount:
            raise core.RemoteError("成交回报数量无效，保留风险额度")
        shares = D(str(pair_quote(pair)[1] or self.settings.shares))
        before = float(order.get("filled") or 0)
        order["filled"] = max(before, float(shares * filled / amount))
        if order["filled"] > before:  # 1.151.0: when a fill was first seen (the snapshot's pace: seconds, a minute with thousands of orders) — the review's 成交时距开场
            # (1.155.53: one withdrawn alone (check_surge) filled before it was off the book, however late its last word is read)
            seen = (int(order.get("gone_ms") or 0) if order.get("pulled") and final_order(row) else 0) or self.now()
            order.setdefault("fill_ms", seen)
            # 1.155.18 (the sixth outside audit, P2-10): what it took, when it was learned (spent_since: this mode's balance checks and the
            # other strategies' — the wallet is one, its balance read now and then)
            if (log := getattr(self, "spent_log", None)) is not None:  # (a stand-in without one: the tests' — nothing to log)
                log.append((time.time() * 1000, (order["filled"] - before) * float(pair_quote(pair)[0] or 0)))
            # 1.154.82 (an outside audit, 11-28): and each increase with its moment — fills_seen, [ms, shares filled by then]: fill_ms
            # alone timed an order's later shares at its first fill (cancel_study kept them at a cut they came after). An order
            # filled before this version starts from its first moment with what it had; past FILLS_SEEN_MAX the last one takes the
            # rest (timed earlier, not later: a cut is not shown sparing what it would not have)
            trail = order.setdefault("fills_seen", [[int(order["fill_ms"]), before]] if before > 0 else [])
            if len(trail) < FILLS_SEEN_MAX:
                trail.append([seen, order["filled"]])
            else:
                trail[-1][1] = order["filled"]
            if pair.get("accounted") and not pair.get("result"):
                # 1.154.33 (an outside review, CR-02): a fill read after its pair was accounted with nothing filled — the account
                # snapshot's rows, read before the cancel (a read of thousands of orders takes minutes), applied after final
                # reads that found nothing: the order's own record still lagging LATE_FILL_MS after the removal (Audit
                # PRE-LATE-FILL: not covered). The shares were written in and the record left accounted at 0: settle_pair and
                # the loop passed it by, its loss never in daily_pnl nor the day's loss stop. Back among the pairs to settle:
                # settle_pair prices it on Predict's result (each caller saves the record, and Ledger.index puts it back
                # among the working ones). A pair already settled on its result is left as it is
                pair["accounted"] = False
                pair.pop("accounted_day", None)
                pair.pop("pnl", None)
                LOG.warning("开盘前预挂 %s：已按没成交结清后又读到成交 %.2f 份，改为等结果结算", pair.get("slug"), order["filled"])
            elif pair.get("accounted") and pair.get("result") in RESULT_PAY:
                self.late_fill(pair, order)
        if order["filled"] > 0:
            self.ledger.note_filled(pair)  # 1.154.22: counted among the mode's fills from this moment, not from the record's next save (Ledger.filled)

    def late_fill(self, pair: dict, order: dict) -> None:
        """1.154.72 (an outside audit, P1-1): a fill read after its pair was settled on Predict's result — the account snapshot's
        rows (a read of thousands of orders takes minutes) stating more than the order's own final read had when the pair was
        settled. The shares were written in and the P&L left as it was settled: 10 shares at 49¢ settled lost (−$4.90), a
        snapshot's 20 after it, and the day's loss stop still read −$4.90 (settle_pair passes an accounted pair by). Priced now
        on the same result at the same price, as settle_pair priced it; a change learned on a day after the pair's own is noted
        on that day (``late``: Ledger.day_pnl counts it there and takes it off the pair's own day — the stop of the day it became
        known sees it, the history keeps each pair's one P&L). Each caller saves the record."""
        up = RESULT_PAY[pair["result"]]
        price = pair_quote(pair)[0]
        pnl = sum(((up if side == "up" else 1 - up) - price) * float(o.get("filled") or 0) for side, o in pair["orders"].items())
        change = pnl - float(pair.get("pnl") or 0)
        if abs(change) < 1e-9:
            return
        today = dt.datetime.fromtimestamp(self.now() / 1000, core.BEIJING).date().isoformat()
        if pair.get("accounted_day") and pair["accounted_day"] != today:
            pair.setdefault("late", []).append({"day": today, "pnl": change, "at": self.now()})
        pair["pnl"] = pnl
        LOG.warning("开盘前预挂 %s：结算后又读到成交 %.2f 份，按原结果重算盈亏 %+.2f（变动 %+.2f，计入 %s）",
                    pair.get("slug"), float(order.get("filled") or 0), pnl, change, today)
        if change < 0:
            # 1.155.14 (an outside audit, 12-07: A4): the day's loss stop judged on it now (loss_booked) — the record indexed as it
            # stands first (the day's figure reads the indexes; a change noted on a later day is in them only from its save), and
            # written by the caller's save, as hold's records are
            if self.ledger.rows.get(pair.get("slug")) is pair:
                self.ledger.hold(pair)
            self.loss_booked(change)

    def loss_booked(self, change: float) -> None:
        """1.155.14 (an outside audit, 12-07: A4): a loss this mode booked — a settlement (settle_pair), a fill read after one
        (late_fill) — judged against the account's day loss cap (LIVE_MAX_DAILY_LOSS_USD: live_check_kill, over the model
        trader's day, this mode's and the rule taker's) at once, as the rule taker judges its own losing settlement (rules). It
        was judged at the model trader's next step only: the stop's notice, its record for the day and the model trader's
        resting orders withdrawn came up to a step late. The owner's count of settlements moves too (live_pnl_epoch): the rule
        taker sums its day figure again at once (pnl_mark), not up to PNL_FRESH_MS on. Never raises."""
        if change > -1e-9:
            return
        owner = self.owner
        held = getattr(owner, "__dict__", None)
        if isinstance(held, dict):
            held["live_pnl_epoch"] = held.get("live_pnl_epoch", 0) + 1
        check = getattr(owner, "live_check_kill", None)
        if callable(check) and getattr(getattr(owner, "config", None), "live_max_daily_loss_usd", 0):
            with contextlib.suppress(Exception):
                check(owner.sim_trades(), self.now())
        # 1.155.18 (the sixth outside audit, P2-07 a): this mode's own line judged now too, and its trip kept (check_loss_stop) — judged
        # at the cancellation loop's next turn only, a win settled beside it (settle_gate: two at a time) brought the day back above
        # the line first: crossed, never kept, the windows quoted on
        with contextlib.suppress(Exception):
            self.check_loss_stop(self.now())
        with contextlib.suppress(Exception):
            self.check_card_stops(self.now())  # 1.155.24: ...and its card's own line, for the same reason — that card's next win would take its day back over it

    def gave_up(self, pair: dict) -> bool:
        """Past the window's start by GIVE_UP_MS: an order Predict cannot show cannot fill any more (it expired before
        the start), and what it shows is final."""
        return self.now() >= pair["start_ms"] + GIVE_UP_MS

    def off_book(self, order: dict) -> None:
        """Predict's word that the order left the book (a removal it confirmed): "removed" — withdrawn, its final fills
        unread — and when (gone_ms), for the read that may end it (final_read_ms)."""
        order.update(state="removed", gone_ms=self.now())

    def final_read_ms(self, order: dict, pair: dict) -> int:
        """When a read of the record of an order off the book is its last word (ended): LATE_FILL_MS after the order was
        known off the book (gone_ms: the removal's confirmation, or the first read that showed it ended). 0 — any time —
        while that is not known (the first read says), and past the give-up (its signature expired a quarter hour ago)."""
        gone = int(order.get("gone_ms") or 0)
        return gone + LATE_FILL_MS if gone and not self.gave_up(pair) else 0

    def ended(self, order: dict, pair: dict) -> None:
        """An order whose record, just read and its fills applied, says it ended: "final" when that record is its last word
        — the whole order filled (nothing more can show), or read LATE_FILL_MS after the order was known off the book
        (final_read_ms) — else "removed": off the book, its final fills still to read (cancel_pair, at the try bookkeep
        books; monitor_pair for a pair that rests on).

        Audit PRE-LATE-FILL: any such read used to end the order, and a pair whose two records, read right after the
        removal, said CANCELLED with nothing filled was accounted there and then (pnl 0) — and nothing reads an accounted
        pair's orders again (due and settle_pair pass it by; the account snapshot shows open orders alone). That read can
        lag the matching: README 1.119.0, the model trader's 300-share order "撤掉、0 成交" by the cancel's read of the same
        GET /orders/{hash}, with 299.99 shares on the account. Shares matched in the seconds before a withdrawal so stayed
        out of this ledger for good: no P&L, nothing in the day's loss stop, the outcome neither in fills_by_outcome nor in
        unverified_outcomes — the model trader's positions check then took them for a fill of an order of its own on that
        side (the 1.131.5 mix-up, with no undo: the pre-open fills read there never cover them) — and a window withdrawn
        early through no fault of its own (supersedable) was quoted again on top of the fill. Held as "removed" instead,
        the order is all a doubt needs: not verified (the outcome stays in unverified_outcomes, the pair reserved and not
        accounted, its window not quoted again), nothing left to cancel, read again. The price is a minute: a pair
        withdrawn with nothing filled is released, and its window quoted again, LATE_FILL_MS after its orders left the
        book, not at once. A withdrawal costs no request more: the read right after a confirmed removal, which could not
        end the order, is not made (cancel_pair), and a read that comes that late anyway (a big withdrawal's, a start's,
        the result's) ends it as before; only an order that ended outside this mode's cancel is read once more. Not
        covered: a record that shows a fill later still, or never (the model trader's backstop for those is the account's
        positions; this mode has none)."""
        if order["state"] == "final":
            return  # (settle_pair reads a final order's record once more for its fills: final it stays)
        order.setdefault("gone_ms", self.now())
        whole = float(order.get("filled") or 0) >= float(pair_quote(pair)[1] or self.settings.shares) - 1e-9
        order["state"] = "final" if whole or self.now() >= self.final_read_ms(order, pair) else "removed"

    def finals_wait(self, pair: dict) -> int:
        """When a pair with nothing left to cancel has its withdrawn orders' final fills read: once each record is its last
        word (final_read_ms) — the one thing left to do for it. 0, nothing to wait for, while an order is still to cancel
        or to find, or when no order waits for such a read."""
        orders = pair["orders"].values()
        if any(o["state"] not in TERMINAL for o in orders):
            return 0
        return max((self.final_read_ms(o, pair) for o in orders if o["state"] == "removed"), default=0)

    def note_open(self, market: dict) -> None:
        """The first time the listing shows one of this mode's windows OPEN (matching on): kept on the pair — how long
        before the start matching begins is what the cancel time should be set against (/preopen shows the median)."""
        slug = str(market.get("categorySlug") or market.get("slug") or "")
        if str(market.get("tradingStatus") or "").upper() != "OPEN":
            return
        # every level's record of the window (1.154.27: looked for among the records not accounted — an active one always is —
        # not all of them, at every market read; and saved in one transaction, not one a level: refresh_active)
        seen = [pair for pair in self.ledger.pending() if pair["phase"] == "active" and not pair.get("open_seen_ms") and window_of(pair) == slug]
        for pair in seen:
            pair["open_seen_ms"] = self.now()
        self.keep(seen)
        if fresh := next((pair for pair in seen if pair.get("fresh") and pair.get("market_id")), None):  # 1.154.91: what is still ahead now
            self.look_once(self.open_looks, slug, lambda: self.look_open(slug, str(fresh["market_id"])))

    def cancel_soon(self, within_ms: int) -> bool:
        """Whether a window of this mode is at its cancel time within ``within_ms`` (an active pair: its orders on the book), or in
        its last stretch with an order out (in_sprint) — 1.155.18 (the sixth outside audit, P1-05): what the web server's heavy
        builds wait for (core.WebServer.busy), as they wait for the rule taker's moments."""
        cut = self.now() + within_ms
        for p in self.ledger.pending():
            if p.get("accounted"):
                continue
            if p.get("phase") == "active" and int(p.get("cancel_ms") or 0) <= cut:
                return True
            if p.get("phase") != "active" and self.in_sprint(p):
                return True
        return False

    def in_sprint(self, pair: dict) -> bool:
        """The last stretch: past the cancel time, before the signed expiry, with an order that may still be on the book —
        the cancel is asked for every SPRINT_MS, whatever the count (the backoff is for after the expiry, when nothing can
        fill any more and only the records are being read)."""
        now = self.now()
        return (now >= pair["cancel_ms"] and now < pair["expires"] * 1000
                and any(o["state"] in {"open", "placing", "unknown"} for o in pair["orders"].values()))

    def try_by(self, pair: dict, retry_ms: int) -> int:
        """1.155.14 (an independent re-check of A2): a closing pair's next try ``retry_ms``, brought forward while an order of it
        may still rest — SPRINT_MS on in its last stretch (in_sprint), and not past its cancel time before that. The loop's
        last-stretch removals (sprint) take only the pairs whose try has come (due): a pair withdrawn early (a pause, a
        card's hold) whose removal did not go out, booked RETRY_MS on and doubling — or RETRY_MAX_MS on while its
        reconcile waited (book_due), the reconcile then failing in a cooldown — rested through its cancel time unasked."""
        now = self.now()
        if self.in_sprint(pair):
            return min(retry_ms, now + SPRINT_MS)
        cancel = int(pair.get("cancel_ms") or 0)
        if now < cancel and any(o.get("state") in {"open", "placing", "unknown"} for o in pair["orders"].values()):  # (in_sprint's own)
            return min(retry_ms, cancel)
        return retry_ms

    def bookkeep(self, pair: dict, save: bool = True, count: bool = True) -> None:
        """A closing or unverified pair's next try: SPRINT_MS on in the last stretch (in_sprint), else RETRY_MS after this one,
        doubling to RETRY_MAX_MS — and, with nothing left but its withdrawn orders' final fills, not before a read of their
        records can end them (finals_wait); closed once nothing is left to cancel; accounted (its money released) once
        every order is verified and nothing filled.

        ``count`` (1.155.14, a second re-check): False at the end of a reconcile whose try was counted as it began (book_due,
        remove_pairs: launch_reconcile) — the next try booked from now on that count. A pass that failed counted twice: the
        next try came 30 s on, then 120 s — not 15, 30, 60 (a pause met by a cooldown withdrew its last pairs half a minute late)"""
        if self.in_sprint(pair):
            pair["retry_ms"] = self.now() + SPRINT_MS
        else:
            tries = int(pair.get("tries") or 0) + 1 if count else max(1, int(pair.get("tries") or 0))
            pair["tries"], pair["retry_ms"] = tries, self.try_by(pair, self.now() + min(RETRY_MS * 2 ** (tries - 1), RETRY_MAX_MS))
        if pair["phase"] != "closed" and all(o["state"] in TERMINAL for o in pair["orders"].values()):
            pair["phase"] = "closed"
        pair["retry_ms"] = max(pair["retry_ms"], self.finals_wait(pair))  # (Audit PRE-LATE-FILL: the read that ends a withdrawn order is made LATE_FILL_MS after it left the book)
        if (not pair.get("accounted") and all(order_verified(o) for o in pair["orders"].values())
                and all(float(o.get("filled") or 0) <= 0 for o in pair["orders"].values())):
            pair.update(accounted=True, accounted_day=dt.datetime.fromtimestamp(self.now() / 1000, core.BEIJING).date().isoformat(), pnl=0.0)
            pair.pop("settle_wait", None)  # (1.154.82: booked — no wait on Predict is left to show: waiting_settle)
            self.released_at.append(self.now())
        if save:
            self.keep(pair)

    async def read_final(self, order: dict, pair: dict, late: bool = False) -> dict | None:
        """An order's own record, for its final fills: final → "final" once that record is its last word (ended: "removed",
        to be read again, till then); none, past the give-up — never placed (no id) or final as known (an id Predict no
        longer answers to). The record, for the caller (None: Predict showed none).

        ``late`` (1.154.54): the read LATE_FILL_MS after a withdrawal, of an order already off the book (cancel_pair) —
        nothing waits on it but the pair's release and its window's next quote. 11-26: a changed setting withdrew 9,400
        pairs, and their 18,700 such reads — two at a time on the cancel client, each taking the key's next token the
        moment it came — left the mode's low traffic none for an hour and a half: the discovery stood in a re-read that
        never got its token (no listing was probed: 扫描 stayed at 09:06:14), the four placement workers in theirs, and not
        one window was quoted, the new listings included. So such a read is the last in the mode's line: it waits while a
        pair is being placed or a known window re-read (behind_placements), and goes out as the mode's low traffic does
        (the api: behind the listings' probes and orders; on the borrowed key when this one is short — through). The
        soonest windows' reads come first (due), so each window is read, released and quoted again in turn — the book
        comes back from the near end within minutes, not all of it hours on — and the listings go on being found and
        placed at once."""
        if late:
            await self.behind_placements()
        if late and self.api is getattr(self, "api_made", None):  # (the tests' own api stands for every client: read there as before)
            row = await self.through(self.api, lambda api: read_order(api, order, pair), trade=True, orders=True)  # (an order read: Trading, 1.154.63)
        else:
            row = await read_order(self.cancel_api, order, pair)  # (1.155.38: /v2 for a Predict-protocol record)
        if row:
            if not order.get("id") and row.get("id") is not None:
                order["id"] = str(row["id"])
            self.apply_fill(order, row, pair)
            if final_order(row):
                self.ended(order, pair)
            elif self.gave_up(pair):  # a record Predict still shows open past the give-up: its signature expired long ago, nothing more can fill
                order.update(state="final", note="开始后 15 分钟记录仍不是终态，签名早已过期：按已知成交记账")
            elif (order["state"] == "removed" and int(order.get("gone_ms") or 0) and self.now() >= int(order["gone_ms"]) + LATE_FILL_MS
                  and str(row.get("status") or "").upper() == "OPEN"):
                # 1.155.18 (the sixth outside audit, P2-01): Predict confirmed its removal (gone_ms: when), yet its record still shows it
                # on the book LATE_FILL_MS on — an order that "removed" (terminal) kept from every withdrawal: this mode's (cancel_pair,
                # withdraw_all, the cancel time's), /live cancel account (following) and the orphan sweep (known) alike, resting
                # into its window's start. Back among the orders on the book, withdrawn again by the pass now under way (or at
                # once by the next one: recancel)
                order["state"] = "open"
                order.pop("gone_ms", None)
                if pair.get("phase") == "closed":
                    pair["phase"] = "closing"
                pair["recancel"] = True
                LOG.warning("开盘前预挂 %s：Predict 回复撤单成功，但 %d 秒后订单记录仍是挂单状态，重新撤单", pair.get("slug"), LATE_FILL_MS // 1000)
        elif self.gave_up(pair):
            if order.get("id"):
                order.update(state="final", note="撤单后按编号查不到记录，按已知成交记账")
            else:
                order.update(state="not_found", note="按哈希查不到，签名已过期：视为从未下单")
        return row

    async def behind_placements(self) -> None:
        """Before a withdrawn order's late final read (read_final): waits while a pair is being placed or a known window
        re-read — FINALS_YIELD_S at the most, so the reads go on whatever holds a placement up. The key's pace gives no
        turns (core.PredictPacer: whoever asks at the right instant has the token), so the order is kept here: the
        listings' probes and orders (ahead of all low traffic at the pacer), the placements and the re-reads that feed
        them, and these reads when none of those is out — which is whenever nothing released is left to quote."""
        if self.fast():
            return  # 1.154.60: the orders take their tokens from a bucket of their own, and the reads' pace is thousands a minute: nothing to stand behind
        began = time.monotonic()
        while (self.placing or self.rereading) and time.monotonic() - began < FINALS_YIELD_S and not self.stopped():
            await asyncio.sleep(FINALS_YIELD_STEP_S)

    async def cancel_pair(self, pair: dict, reason: str, *, record: bool = True, counted: bool = False) -> None:
        # ``record`` (1.155.14, an independent re-check of A3): False on the way out (stop_unknown) — nothing written as the pass
        # goes: a controller that crashed on a ledger it cannot write raised at the first save below, before any look-up was made.
        # ``counted`` (1.155.14, a second re-check): the pass's try was counted as it was booked (launch_reconcile) — its end books
        # the next one from now without counting another (bookkeep)
        if pair["slug"] in self.cancelling:
            return
        self.cancelling.add(pair["slug"])
        save = self.keep if record else (lambda row: None)  # (1.155.43: a write that fails holds back no removal of the pass)
        try:
            if self.fast() and self.finals_only(pair):
                await self.cooled()  # (...not into a cooldown: see there)
            if self.fast() and self.finals_only(pair):
                # 1.154.60: nothing left of the pair but its withdrawn orders' final reads, now due — the thousands a mass withdrawal
                # leaves. Both orders read together, and the pair saved once when both are in (bookkeep): a read changes nothing
                # at Predict, so a pair not saved after a crash is simply read again. One after the other, with a save at the
                # start, after each read and at the end, a pair took two round trips and four waits for the disk
                if pair.get("reason") != reason:
                    pair["reason"] = reason
                answers = await asyncio.gather(*(self.read_final(order, pair, late=True) for order in pair["orders"].values() if order["state"] == "removed"),
                                               return_exceptions=True)
                for answer in answers:
                    if isinstance(answer, BaseException):
                        raise answer  # (the next try is booked already — book_due — and reads them again)
                self.bookkeep(pair, save=record, count=not counted)
                return
            pair.update(phase="closing" if pair["phase"] != "closed" else "closed", reason=reason)
            save(pair)
            missed: Exception | None = None  # (1.155.14: a look-up by hash that failed — raised once the pass is done, below)
            # 1.155.14 (an outside audit, 12-07: A1): the orders with an id first — their removal needs no look-up. In the sides' order,
            # a look-up by Up's hash that failed (a cooldown refuses every read, a 5xx, a timeout) raised out of the pass before
            # Down's removal was sent: a confirmed side rested on, every retry failing the same way while the cooldown lasted.
            # 1.155.18 (the sixth outside audit, P1-04): and the ones off the book already ("removed": only their final read is
            # left) last of all — such a read, before the other side's removal, held it back behind the placements (late: up to
            # FINALS_YIELD_S) and, failing (a read's cooldown that holds no cancel, a 5xx), raised out of the pass before it; so
            # did the read after a removal Predict answered "nothing to remove". Each read's failure is noted as a look-up's is
            for order in sorted(pair["orders"].values(), key=lambda o: (o["state"] == "removed", not o.get("id"))):
                if order["state"] == "prepared":
                    order["state"] = "not_sent"
                    drop_signature(order)  # (never to be sent: 1.154.33, R24)
                    save(pair)
                    continue
                if order["state"] in NEVER_PLACED or order["state"] == "final":
                    continue
                if order["state"] == "removed":  # removed: its final fills, read once more (nothing is left to cancel)
                    if self.now() >= self.final_read_ms(order, pair):  # ...once that read can end it (ended), not before
                        try:
                            await self.read_final(order, pair, late=not self.gave_up(pair))  # (1.154.54: behind the placements — not once its window is long over: the result's booking waits on it)
                        except Exception as error:
                            missed = missed or error  # (1.155.18, P1-04: noted, the pass goes on)
                            continue
                        save(pair)
                    if order["state"] != "open":
                        continue
                    # (1.155.18, P2-01: read back still on the book — read_final put it back among the open ones: withdrawn below)
                # Unknown submissions are reconciled by their original hash.
                if not order.get("id"):
                    try:
                        row = await read_order(self.cancel_api, order, pair, digest=order["hash"])  # (1.155.38: /v2 for a Predict-protocol record)
                    except Exception as error:
                        # 1.155.14 (an outside audit, 12-07: A1): noted, the pass goes on — the pair booked below (its next try) and the
                        # error raised at the end, for the caller to note as before
                        missed = missed or error
                        continue
                    if row and row.get("id") not in (None, ""):
                        order["id"] = str(row["id"])
                        self.apply_fill(order, row, pair)
                    elif row:
                        # 1.155.14 (an outside audit, 12-07: A1): a record found by the hash with no id in it (as read_final and the
                        # account snapshot take one only when there): nothing to withdraw it by this pass. It raised a KeyError here —
                        # the pass ended, the pair not booked, every try alike
                        missed = missed or core.RemoteError("按哈希查到的订单记录没有订单号，这次撤不到")
                        continue
                    elif self.gave_up(pair):
                        order.update(state="not_found", note="按哈希查不到，签名已过期：视为从未下单")
                        save(pair)
                        continue
                    else:
                        continue
                pair.setdefault("cancel_sent_ms", self.now())
                try:
                    async with self.singles:  # (1.155.38: /v2 for a Predict-protocol record)
                        # 1.155.44: in its last stretch the answer waited for as a cancel time's batch waits (CANCEL_ANSWER_S); past it, the
                        # orders expired and only the books to close, as ever: a Predict slow to answer is heard out
                        result = await remove_one(self.cancel_now(), order["id"], pair, CANCEL_ANSWER_S if self.in_sprint(pair) else None)
                except Exception as error:
                    # 1.155.14 (an independent re-check of A1): a removal that failed (a cooldown, a 5xx, a timeout) is noted as a
                    # failed look-up is — the pair's other order still withdrawn this pass, the pair booked below (its next try:
                    # it raised out before, the pair kept the try book_due had pushed RETRY_MAX_MS on while this pass waited)
                    missed = missed or error
                    continue
                if order["id"] in result["removed"]:
                    self.off_book(order)
                    pair.setdefault("cancel_done_ms", self.now())
                    save(pair)
                    if self.now() < self.final_read_ms(order, pair):
                        continue  # the fills before the removal are read LATE_FILL_MS on, at the try bookkeep books: a read now could not end the order (ended)
                try:
                    await self.read_final(order, pair)  # not removed on Predict's word (it ended some other way, or rests on), or long past its window: what its record says now
                except Exception as error:
                    missed = missed or error  # (1.155.18, P1-04: the other side's removal is not given up for it)
                    continue
                save(pair)
            self.bookkeep(pair, save=record, count=not counted)
            if missed is not None:
                raise missed  # (1.155.14, A1: the next try booked above; launch_reconcile's caller notes it in the status, a placement's worker in its own)
        finally:
            self.cancelling.discard(pair["slug"])
            if pair.pop("recancel", False):
                pair["retry_ms"] = 0  # (1.154.76, P0-4: a side answered open while this pass ran — the loop's next turn withdraws it)

    async def cooled(self) -> None:
        """Waits out a cooldown of the mode's client (a 429: twenty seconds), COOL_WAIT_S at the most, before a withdrawn
        pair's final reads (cancel_pair, at Predict's real limits). Such a read met the cooldown at once, unsent — and so did
        the next pair's, and the next: in a cooldown's twenty seconds every one of the thousands of withdrawn pairs waiting
        went through its try, each booked for its next a quarter, a half, one, two minutes on (bookkeep), and when the
        cooldown ended there was nothing due to read (a simulation of the limits given too high: the reads stood for a
        minute after each 429). A pair waits here instead, its turn kept."""
        began = time.monotonic()
        while not self.stopped() and time.monotonic() - began < COOL_WAIT_S:
            left = getattr(self.api, "blocked_until", 0.0) - time.monotonic()
            if left <= 0:
                return
            await asyncio.sleep(min(left, 0.5) + 0.01)

    def finals_only(self, pair: dict) -> bool:
        """Whether all that is left to do for a withdrawn pair is to read its orders' final fills, and those reads are due:
        withdrawn (closing — or closed already: bookkeep closes a pair once nothing of it is left to cancel) and not
        accounted, the window not long over (the give-up has its own words for a record), every order off the book for
        good — "removed" with its final read's time come (final_read_ms), or in a state that needs nothing more — and one
        of them "removed" at least."""
        if pair["phase"] not in ("closing", "closed") or pair.get("accounted") or self.gave_up(pair):
            return False
        orders = list(pair["orders"].values())
        removed = [o for o in orders if o["state"] == "removed"]
        return bool(removed) and all(o["state"] in TERMINAL for o in orders) and all(self.now() >= self.final_read_ms(o, pair) for o in removed)

    async def settle_pair(self, pair: dict) -> None:
        """Official resolution + fresh final fills; never settle on a local candle."""
        import live
        if pair.get("accounted") or self.now() < settle_from(pair):
            return
        if self.now() - int(pair.get("settle_checked") or 0) < 60_000:
            return
        pair["settle_checked"] = self.now()
        market = await self.cancel_api.market(pair["market_id"])
        resolution = core.predict_resolution(market)
        settled = core.PredictFeed.market_settled(market if isinstance(market, dict) else {})
        if not resolution or not settled:
            # 1.154.81: what Predict says of the market while it is not done with it — shown by the check (settle_waiting), and
            # the pair not called stuck for SETTLE_WAIT_MAX_MS past its end (stuck_pairs) once both sides are read to the end
            # (waiting_settle, 1.154.82). Saved with the record at its next save (Ledger.save writes the whole pair), the wait
            # counted from its first look across a restart
            wait = pair.get("settle_wait") or {}
            pair["settle_wait"] = {"since": int(wait.get("since") or self.now()), "at": self.now(),
                                   "status": str((market or {}).get("status") or "") if isinstance(market, dict) else "",
                                   "result": str((resolution or {}).get("name") or "")}
        else:
            # 1.154.82 (an outside audit, 11-28): Predict is done with the market — whatever keeps the pair from its booking now is its
            # own orders' reads (a stuck pair, as any other), never a wait on Predict. Kept, the wait went on saying 市场状态
            # REGISTERED and held the 仍未结清 notice back till SETTLE_WAIT_MAX_MS past the end
            pair.pop("settle_wait", None)
        if not resolution:
            return
        if not settled:
            # 1.154.77 (an outside audit's "to verify" 1): a result named before Predict calls the market settled may still be a
            # proposal — settled on it, a result that flips later stood in the P&L and the day's loss stop. Both words, as the
            # redeem (RDM-OPEN-SHAPES); read again in a minute (settle_checked)
            return
        if resolution.get("split"):
            up = 0.5
        elif str(resolution.get("name") or "").lower() in live.UP_WORDS:
            up = 1.0
        elif str(resolution.get("name") or "").lower() in live.DOWN_WORDS:
            up = 0.0
        else:
            return
        for order in pair["orders"].values():
            if order["state"] in NEVER_PLACED:
                continue
            await self.read_final(order, pair)
            if order["state"] != "final" and order["state"] not in NEVER_PLACED:
                self.keep(pair)
                return  # a record that is not final yet keeps the full reservation (past the give-up it is final as known)
        price = pair_quote(pair)[0]  # the pair's own price (the settings may have changed since it was placed)
        pair.update(accounted=True, accounted_day=dt.datetime.fromtimestamp(self.now() / 1000, core.BEIJING).date().isoformat(),
                    result="split" if up == 0.5 else "up" if up == 1.0 else "down",
                    pnl=sum(((up if side == "up" else 1 - up) - price) * float(order.get("filled") or 0) for side, order in pair["orders"].items()))
        if all(o["state"] in TERMINAL for o in pair["orders"].values()):
            # 1.154.76 (an outside audit, P2-6): closed with its accounting — every order read final above. It stayed "closing": a
            # settled pair walked by every withdrawal's scan and the cancellation loop's looks, never archivable
            pair["phase"] = "closed"
        self.keep(pair)
        self.loss_booked(float(pair["pnl"]))  # 1.155.14 (an outside audit, 12-07: A4): a loss, judged against the day's cap now
        if any(float(order.get("filled") or 0) > 0 and (up == 0.5 or (side == "up") == (up == 1.0)) for side, order in pair["orders"].items()):
            soon = getattr(self.owner, "live_redeem_soon", None)
            if callable(soon) and getattr(self.owner.config, "live_auto_redeem", False):
                # a fill on the winning side: redeemed within seconds (1.131.3), the USDT back for the next quotes — the market named,
                # so that round reads it first (1.150.0, audit RDM-SOON-NO-TARGET: it only moved the clock, and with more than forty
                # markets unjudged the round spent its reads elsewhere and the win waited for a later one)
                soon(str(pair.get("market_id") or ""))

    def monitor_reads(self, pair: dict, now_ms: int, covered: bool) -> bool:
        """Whether a look at this resting pair (monitor_pair) would read one of its orders: an open one the account snapshot
        does not cover (``covered``: the snapshot is fresh), or one found ended whose final read has come. The cancellation
        loop asks before it makes the look's task (1.154.20)."""
        for order in pair["orders"].values():
            if order["state"] != "open" and not (order["state"] == "removed" and now_ms >= self.final_read_ms(order, pair)):
                continue
            if covered and order.get("id") in self.listed_ids and not order.get("pulled"):
                continue
            return True
        return False

    async def monitor_pair(self, pair: dict) -> None:
        """An order ID is not proof that a deferred post-only order was accepted."""
        if (pair["phase"] != "active" or not self.account_at or self.now() - int(pair.get("created_ms") or 0) < 10_000
                or self.now() - int(pair.get("checked_ms") or 0) < 5_000):
            return  # (no snapshot yet: the first one covers every resting order at once — no burst of reads at a start)
        pair["checked_ms"] = self.now()
        rejected = read = False
        for order in pair["orders"].values():
            # an open order — or one this look found ended a while ago (with a fill: the pair rests on), now that a read of its record can end it (ended)
            if order["state"] != "open" and not (order["state"] == "removed" and self.now() >= self.final_read_ms(order, pair)):
                continue
            if order.get("pulled"):  # 1.155.53: let go of by this mode, that side alone (check_surge): nobody else's doing, the other side rests on
                await self.read_pulled(order, pair)
                read = True
                continue
            if order.get("id") in self.listed_ids and self.now() - self.account_at <= self.account_stale_ms():
                continue  # one paginated account snapshot covers every healthy resting order
            row = await self.through(self.api, lambda api: read_order(api, order, pair), trade=True, orders=True)  # (1.155.38: /v2 for a Predict-protocol record)
            if row is None:
                continue  # replication lag is not a zero-fill rejection
            read = True
            self.apply_fill(order, row, pair)
            if final_order(row):
                self.ended(order, pair)  # its last word only LATE_FILL_MS after it was seen ended: "removed" till then, and read again (Audit PRE-LATE-FILL)
                withdrawn = (str(row.get("status") or "").upper() in WITHDRAWN_STATUSES
                             and (not pair_v2(pair) or str(row.get("statusReason") or "").upper() in PREDICT_OWN_REASONS))
                if order["filled"] > 0:
                    if withdrawn:
                        self.note_taken_off(pair, order)  # (partly filled, its rest withdrawn: one of those taken off as well)
                else:
                    rejected = True
                    if not self.note_refusal(order, row, pair) and withdrawn:
                        self.note_taken_off(pair, order)
        if read:
            # Audit PRE-MONITOR-SAVES: saved only when a record was read (a fill or a final state may have changed). checked_ms
            # is pacing only (the same dict sits in ledger.rows, so the next look is paced from memory; after a restart a
            # stale value just makes the first look due at once). A look that every fresh account snapshot covered read
            # nothing and has nothing to make durable — before, it still cost one fsync'd commit (synchronous=FULL) on the
            # event loop per resting pair every MONITOR_MS, i.e. hundreds a second with a full book of pairs.
            self.keep(pair)
        if rejected:
            await self.cancel_many([pair], "一边未成交即结束，撤掉另一边")

    def note_refusal(self, order: dict, row: dict, pair: dict) -> bool:
        """An order of a pair still resting that its record shows ended with nothing filled: noted, when that was Predict's doing — its deferred
        refusal (a post-only order that would cross) — with what the record says of it, and when (1.154.65: the status's reasons; quoted
        again REFUSED_RETRY_MS on, supersedable). False: it was not, the account itself took it off.

        1.155.41: on Predict's new protocol an order the book itself closed is one too. There a post-only order that would cross is
        answered 201 and closed right after as CANCELLED with statusReason REJECTED_POST_ONLY — no status of REFUSED_STATUSES — so it
        was not taken for a refusal: nothing said why, and the level was quoted again as soon as the pair was accounted (a minute on)
        at the same price into the same book, five times in a few minutes (MAX_ATTEMPTS), each two orders, a removal and the reads.
        Any reason but the account's own removal (USER through the API, ONCHAIN on the Exchange) is Predict's doing ("a value you
        don't recognise: a closed order", its docs say)."""
        if not (str(row.get("status") or "").upper() in REFUSED_STATUSES
                or (pair_v2(pair) and str(row.get("statusReason") or "").upper() not in PREDICT_OWN_REASONS)):
            return False
        order["refused"] = True
        why = next((str(row.get(f)) for f in REFUSAL_FIELDS if row.get(f)), "")
        order["refused_why"] = (str(row.get("status") or "").upper() + (f"：{why}" if why else ""))[:120]
        pair["refused_ms"] = self.now()
        order["refused_ctx"] = ctx = self.refusal_context(pair, order)  # 1.154.81: the market's bids and the balance then
        self.note_refused(pair, ctx, why)  # 1.154.82: into refusal_line's table, by the level's placement
        self.refusals.append(ctx)
        return True

    async def read_pulled(self, order: dict, pair: dict) -> None:
        """1.155.53: the record of an order this mode let go of alone (check_surge) — by the pair's look, or when Predict says there is nothing to
        remove: its fills and its end booked as any order's. Ended by Predict before the request came, it is a refusal like another."""
        row = await self.read_final(order, pair, late=order["state"] == "removed")
        if row and pair["phase"] == "active" and final_order(row) and not order["filled"] and not order.get("refused"):
            self.note_refusal(order, row, pair)

    def check_surge(self, now_ms: int) -> None:
        """1.155.53, 急涨急跌时撤掉一边 (PREOPEN_BTC5_SURGE), at every turn of the cancellation loop: over the last seconds before the next BTC
        5-minute round's cancel time (PREOPEN_BTC5_SURGE_SECONDS), BTC up by PREOPEN_BTC5_SURGE_PCT or more on where it was five minutes
        before takes the round's bids on Up off the book, down by as much those on Down — that side at every level, in one request
        beside the loop (pull). The pairs rest on with their other side to their cancel time, every other round is left alone; and
        what was withdrawn stays so whatever BTC does next: nothing is placed that near a start (before_send; the setting is held to it).

        Why that side: thirty days of BTC 5-minute's own fills (to 12-29). What the side BTC had just run to was given in the last minute
        and a half cost 45¢ a share and won 45% of the time to 12-16, a third of it since 12-17; the other side's fills, and either side's
        in quiet minutes, were not like that.

        Each look goes by what BTC did over the five minutes before it, as the replay of those fills did: a round in which it runs one way
        and then the other loses both sides, one after the other (one round in fifty of those with a side withdrawn; what the second had
        still filled came to nothing either way).

        A side is let go of by the marks on its orders (pulled: when, on what move), kept with the records: one whose removal is not
        confirmed is asked for again every SPRINT_MS, by the next controller too, till the round's cancel time takes what is left."""
        s, card = Settings.from_config(self.owner.config), core.PREOPEN_SURGE_CARD  # (as they are at each look: a change of them starts nothing again)
        if not s.surge or s.surge_clash or card not in self.settings.markets:
            self.surge_start, self.surge_looks, self.surge_dark, self.surge_told = 0, [0, 0], 0, False
            return
        rolling = next(r for r in core.preopen_cards() if r.key == card)
        row = getattr((getattr(self.owner, "binance_streams", None) or {}).get(rolling.venue), "latest", {}).get(rolling.symbol) or {}
        with contextlib.suppress(TypeError, ValueError, KeyError):
            self.trail.add(int(row["time"]), float(row["price"]))  # the last trade pushed, by its own time
        start = now_ms - now_ms % rolling.window_ms + rolling.window_ms
        first = start - s.surge_seconds * 1000
        if now_ms < first - SURGE_WARM_S * 1000:
            return
        rows = [p for p in self.ledger.window_rows(f"{rolling.prefix}{start // 1000}")
                if p["phase"] == "active" and now_ms < int(p["cancel_ms"]) and p["slug"] not in self.placing]
        if not rows:
            return
        self.read_btc(rolling.symbol, now_ms)
        if now_ms < first:
            return
        move = self.trail.move(now_ms)
        self.price_dark(start, move)
        sides = {side: o["pulled"]["move"] for p in rows for side, o in p["orders"].items() if o.get("pulled")}  # (let go of before: whatever is left of it goes)
        if move is not None and abs(move) * 100 >= s.surge_pct - 1e-9:
            sides.setdefault("up" if move > 0 else "down", round(move, 6))
        for side, by in sides.items():
            out = {str(o["id"]): (p, o) for p in rows if (o := p["orders"].get(side)) and o.get("id") and o["state"] not in TERMINAL
                   and now_ms - int((o.get("pulled") or {}).get("asked") or 0) >= SPRINT_MS}
            if not out:
                continue
            fresh = [p for p, o in out.values() if not o.get("pulled")]
            for _, o in out.values():
                o["pulled"] = {"at": now_ms, "move": by, **(o.get("pulled") or {}), "asked": now_ms}
            if fresh:
                self.keep(fresh)  # (before the request: whoever takes the records over knows which side was let go of)
                LOG.info("开盘前预挂 %s：BTC 5 分钟里 %+.2f%%，撤掉买%s单 %d 张（开场前 %.0f 秒）", window_of(fresh[0]), by * 100, SIDE_WORDS.get(side, side),
                         len(out), (start - now_ms) / 1000)
            key = f"surge:{start}:{side}:{now_ms}"
            self.settling[key] = asyncio.create_task(self.pull(out), name=key)

    async def pull(self, by_id: dict[str, tuple[dict, dict]]) -> None:
        """These orders withdrawn, each pair's other side left as it is (check_surge). One Predict says is not there has its record read (filled whole,
        or gone by a request whose answer was lost); one the answer left out, or a request that failed, is check_surge's to ask for again."""
        def answered(removed: list[str], noop: list[str]) -> None:
            touched = [by_id[oid] for oid in removed if oid in by_id and by_id[oid][1]["state"] not in TERMINAL]
            for _, order in touched:
                self.off_book(order)
            self.keep([pair for pair, _ in touched])
        try:
            result = await self.remove_ids(self.cancel_now(), list(by_id), {oid for oid, (pair, _) in by_id.items() if pair_v2(pair)},
                                           workers=BULK_WORKERS, patient=False, stop=self.owner.stopping.is_set, on_answer=answered, now_ms=self.now,
                                           answer_s=lambda ids: CANCEL_ANSWER_S)
            for pair, order in [by_id[oid] for oid in result["noop"] if oid in by_id]:
                if order["state"] not in TERMINAL:
                    await self.read_pulled(order, pair)
                    self.keep(pair)
            if result["errors"]:
                self.error = result["errors"][-1]
        except Exception as error:  # (a read above: monitor_pair, and the round's own withdrawal, read it again)
            self.error = core.clean_error(error) or type(error).__name__

    def read_btc(self, symbol: str, now_ms: int) -> None:
        """The seconds the looks want a price of and the pushes left without one, read beside the loop (Binance's 1-second candles): the price
        now, and those five minutes back that this look and the next ones measure from — after a start, or with the push silent."""
        second, back = now_ms // 1000, now_ms // 1000 - core.PREOPEN_SURGE_BACK_S
        gaps = [s for s in range(back, back + 3 * SURGE_GAP_S, SURGE_GAP_S) if self.trail.near(s) is None]
        if self.trail.near(second, SURGE_FRESH_S) is None:
            gaps.append(second)
        reading = self.settling.get("surge:read")
        if not gaps or now_ms < self.surge_read_ms or (reading is not None and not reading.done()):
            return
        self.surge_read_ms = now_ms + self.surge_wait_ms

        async def read() -> None:
            try:
                self.trail.fill(await core.binance_spot("klines", symbol=symbol, interval="1s", startTime=(gaps[0] - SURGE_GAP_S) * 1000, limit=1000))
                self.surge_error, self.surge_wait_ms = "", SURGE_READ_MS
            except Exception as error:
                self.surge_error = core.clean_error(error) or type(error).__name__
                self.surge_wait_ms = min(self.surge_wait_ms * 2, SURGE_READ_MAX_MS)
        self.settling["surge:read"] = asyncio.create_task(read(), name="surge:read")

    def price_dark(self, start: int, move: float | None) -> None:
        """The rounds on end most of whose looks have had no price (surge_dark; a round is counted as the next one's looks begin): at such a look
        both sides rest, as with the switch off. The owner told once SURGE_DARK_ROUNDS of them have gone by, and once one has had its price again."""
        if start != self.surge_start:
            looks, dark = self.surge_looks
            self.surge_dark = self.surge_dark + 1 if dark * 2 > looks else 0
            if self.surge_dark >= SURGE_DARK_ROUNDS and not self.surge_told:
                self.surge_told = self.notify(f"⚠️ BTC 5 分钟的“急涨急跌时撤掉一边”开着，但连着 {self.surge_dark} 场大半时间拿不到 BTC 现价，没法判断"
                                              + (f"（{self.surge_error}）" if self.surge_error else "") + "。拿不到的时候两边都照挂到撤单时间；现价回来后自动接着判断。",
                                              key="preopen:surge:dark")
            elif self.surge_told and not self.surge_dark:
                self.surge_told = False
                self.notify("✅ BTC 现价回来了，BTC 5 分钟的“急涨急跌时撤掉一边”接着判断。", key="preopen:surge:back")
            self.surge_start, self.surge_looks = start, [0, 0]
        self.surge_looks[0] += 1
        self.surge_looks[1] += move is None

    def surge_line(self) -> str:
        """/preopen's line of it: how it is set, where BTC stands now, what it withdrew over the last day. "" while off with nothing withdrawn."""
        now, s, card = self.now(), Settings.from_config(self.owner.config), core.PREOPEN_SURGE_CARD
        on = s.surge and card in self.settings.markets
        # (an order each: when it was let go of, on what move, its round, its side, when it was known off the book by that — 0: not)
        marks = [(int(mark["at"]), float(mark["move"]), int(p["start_ms"]), side, gone) for p in self.ledger.rows.values()
                 if p.get("key") == card and now - int(p.get("start_ms") or 0) < core.DAY_MS for mark, side, gone in pulled_marks(p)]
        if not on and not marks:
            return ""
        text = "BTC 5 分钟急涨急跌撤一边：" + ("开着" if on else "关着")
        if on and s.surge_clash:
            text += f"，但没起作用：⚠️ {s.surge_clash}"
        elif on:
            text += (f"，开场前 {s.surge_seconds}～{self.settings.timing(card).cancel_seconds} 秒里，BTC 比 5 分钟前涨满 {s.surge_pct:g}% 就撤买涨、跌满就撤买跌，"
                     "没撤的照挂到撤单时间")
            if self.surge_dark:
                text += f"；⚠️ 最近 {self.surge_dark} 场大半时间拿不到 BTC 现价，没法判断" + (f"（{self.surge_error}）" if self.surge_error else "")
            elif (move := self.trail.move(now)) is not None:
                text += f"；眼下 {move:+.2%}"
        day = [x for x in marks if x[4]]
        left = f"{len(marks) - len(day)} 张没撤到（先被吃完，或没确认撤掉）" if len(marks) > len(day) else ""
        if not day:
            return text + "；近 24 小时" + (f"有 {left}" if left else "还没撤过") + "\n"
        rounds = {side: len({x[2] for x in day if x[3] == side}) for side in ("up", "down")}
        at, move, start, side, _ = max(day)
        last = [x[4] for x in day if x[2:4] == (start, side)]
        return (text + f"；近 24 小时撤了 {len({x[2] for x in day})} 场（买涨 {rounds['up']} 场、买跌 {rounds['down']} 场，共 {len(day):,} 张"
                + (f"，另有 {left}" if left else "") + f"），最近一次 {day_hms(at, now)}："
                f"BTC {move:+.2%}，开场前 {(start - at) / 1000:.0f} 秒撤买{SIDE_WORDS.get(side, side)} {len(last)} 张，{(max(last) - at) / 1000:.1f} 秒撤完\n")

    async def cancel_all(self, reason: str, free: bool = False, deadline_s: float | None = None) -> dict:
        return await self.cancel_many([p for p in list(self.ledger.rows.values()) if p["phase"] != "closed"], reason, free, deadline_s)

    def unknown_orders(self, now_ms: int) -> int:
        """1.154.85 (an outside audit, 11-28: N01): the orders of the records not closed that may rest with no id to withdraw them by —
        a placement whose answer went missing ("unknown") or is still on its way ("placing") — their signed expiry still ahead
        (resting_orders' own end). No batch takes them (removable_ids): each is looked up by its hash (cancel_pair), withdrawn once
        found; withdraw_all's reply names them."""
        return sum(1 for p in self.ledger.rows.values() if p["phase"] != "closed" and now_ms < (int(p.get("expires") or 0) * 1000 or int(p.get("start_ms") or 0))
                   for o in (p.get("orders") or {}).values() if not o.get("id") and o.get("state") in {"unknown", "placing"})

    def unsure_said(self, result: dict) -> str:
        """What a withdrawal's answers left unsaid (remove_pairs' result), "" for nothing."""
        # 1.155.10 (outside audits, 12-04: A R01): the ids Predict's answer left out of both its lists (unanswered: one try, the
        # few) — neither removed nor said gone, they may rest. They were counted as neither: a stop whose answers named none of
        # its orders came back green (its pre-open line empty), the orders still up — and on a crashed controller nothing asks
        # again before their signed expiry. /live cancel account, the orphan sweep and the rule taker's withdrawal count them
        k = len(result.get("unanswered") or [])
        return "" if not k else (f"{k} 张结果未知（Predict 的应答里没有它们：可能已撤，也可能还挂着；"
                                 + ("本模式的撤单循环稍后接着撤）" if self.alive else "各自到期前仍可能挂着；重新打开预挂会接着撤，或再发一次）"))

    def left_said(self, result: dict) -> str:
        """What a few orders' withdrawal here and now (cancel_many's result) left on the book, and why; "" for nothing. Read by the
        stop's verdict as well ("没撤成": LiveBot.live_cancel_failed)."""
        missed, silent = len(result["failed"]) + len(result["left"]), self.unsure_said(result)
        if not missed:
            return ("预挂单有 " if self.alive else "预挂模式已停止：") + silent if silent else ""
        why = result["errors"][-1] if result["errors"] else "没发出"
        if not self.alive:
            return f"预挂模式已停止：还有 {missed} 张没撤成（{why}；各自到期前仍挂着；重新打开预挂会接着撤，或再发一次）" + (f"；{silent}" if silent else "")
        return f"预挂单还有 {missed} 张没撤成（{why}）：本模式的撤单循环稍后接着撤" + (f"；{silent}" if silent else "")

    async def withdraw_all(self, reason: str) -> str:
        """An operator's withdrawal of this mode's orders (the pause, /live cancel, the emergency stop), the pause already set
        by the caller (1.141.0): a few withdrawn here and now; a book of more than BULK_MIN_IDS left to the cancellation
        loop, which withdraws it in batches — the command answers at once instead of minutes later. The reply's line.
        1.154.85 (an outside audit, 11-28: N01): it also names, as 结果未知, the orders that may rest with no id to withdraw them
        by (unknown_orders) — counted only by their ids, they left the reply empty (an emergency stop's ✅) while one could rest."""

        def named(text: str) -> str:
            k = self.unknown_orders(self.now())
            if not k:
                return text
            what = (f"{k} 张下单结果未知（没有订单号，这次撤不到：可能没下成，也可能还挂着；"
                    + ("本模式按哈希接着核对，查到就撤）" if self.alive else "按哈希核对一次，查到就撤，查不到的各自到期前仍可能挂着）"))
            return f"{text}；另有 {what}" if text else (f"预挂单有 {what}" if self.alive else f"预挂模式已停止：{what}")
        n = sum(len(removable_ids(p)) for p in self.ledger.rows.values() if p["phase"] != "closed")
        if n <= BULK_MIN_IDS or not self.alive:
            # Audit PRE-PAUSE-STRIKES: an operator's stop is not the window's doing, so the resting pairs withdrawn here and
            # now are free (counts_against), as the cancellation loop's withdrawal of a bigger book always was
            # ("到时撤单或真实交易暂停", free=True). They used to keep the operator's reason without the mark: a pause, /live
            # cancel all or the emergency stop of BULK_MIN_IDS ids or fewer (PREOPEN_AHEAD_MINUTES=60 with BTC alone: about
            # eight), or of any book once the controller had crashed, counted one failure against every withdrawn window's
            # level — three pauses and the window was never quoted again ("失败满 3 次"), against PREOPEN.md (停止或暂停预挂
            # 撤掉的不算次数); whether a pause counted depended on the book's size. Only the active pairs: one already closing
            # on its own failure (a side not confirmed or ended unfilled, the market's status) keeps its count —
            # cancel_all(free=True) would erase it, and the cap with it. cancel_all below saves the marks (cancel_many saves
            # every pair it withdraws, with no await before).
            for pair in self.ledger.rows.values():
                if pair["phase"] == "active":
                    pair["free"] = True
        if n <= BULK_MIN_IDS:
            # 1.150.0 (Audit XR-STOP-OK-PREOPEN): the few withdrawn here and now say what did not go. This answered "" whatever
            # the removals did, and the emergency stop's verdict (LiveBot.live_control, Audit LIVE-STOP-OK) reads "没撤成" in this
            # line alone: a stop whose pre-open removals all failed (a server error, the sign-in refused, a cooldown on the key)
            # on a book of BULK_MIN_IDS ids or fewer — PREOPEN_AHEAD_MINUTES=60 with BTC alone, or the 30 a crashed controller's
            # first try left — came back ok=True, a green toast, with the bids still up; on a crashed controller nothing tries
            # again (no loop) before their signed expiry. Counted from the removals' own answer, as the bulk status and /live
            # cancel account count it: failed (the request failed) and left (never sent) are misses; Predict's "noop" (nothing
            # to remove: the order is gone) and an id its answer left out are not — the ledger still says "open" for those
            # until the reconcile reads them, so a recount of removable_ids here would turn an ordinary stop red. The same
            # requests go out as before; only the reply changes (the stop, /preopen pause and /live cancel all print it).
            return named(self.left_said(await self.cancel_all(reason)))
        if not self.alive:  # 1.141.1: no loop to leave them to — here, for DEAD_WITHDRAW_S at most (the command waits)
            result = await self.cancel_all(reason, deadline_s=DEAD_WITHDRAW_S)
            # 1.155.10 (outside audits, 12-04: A R01): counted from the removals' own answer, as above — a recount of removable_ids
            # took an order Predict answered "noop" for (gone already; the ledger says "open" until the reconcile reads it) for one
            # not withdrawn: a stop red over orders long gone. One left out of the answers is 结果未知 (unsure)
            left, silent = len(result["failed"]) + len(result["left"]), self.unsure_said(result)
            gone = n - left - len(result.get("unanswered") or [])
            if not left and not silent:
                return named(f"预挂模式已停止：{n} 张预挂单已撤")
            why = result["errors"][-1] if result["errors"] else "没发出"  # (1.155.50: said here, as for the few — the whole status page under the answer said it)
            return named(f"预挂模式已停止：{DEAD_WITHDRAW_S} 秒内撤了 {gone} 张"
                         + (f"，还有 {left} 张没撤成（{why}；各自到期前仍挂着；重新打开预挂会接着撤，或再发一次）" if left else "") + (f"；{silent}" if silent else ""))
        return named(f"正在分批撤 {n} 张预挂单（{self.remove_limit().text()}），/preopen 看进度")

    async def cancel_many(self, pairs: list[dict], reason: str, free: bool = False, deadline_s: float | None = None,
                          patient: bool | None = None) -> dict:
        """Bulk removals first; slow hash/fill reads never queue known IDs behind them. ``free``: a withdrawal that was not
        the window's doing — it does not count against its MAX_ATTEMPTS (counts_against). 1.141.0: the removals in batches
        at Predict's measured size (remove_pairs), a rate limit waited out when there are many. Returns remove_pairs' result
        (1.150.0: withdraw_all's reply says what it could not withdraw). ``patient``: remove_pairs' own (1.155.14, an outside
        audit, 12-07: A2) — False from the cancellation loop's own turn (its windows at their cancel time, a card's hold):
        one try each, whatever their number, what that leaves taken on as a closing pair's (sprint, bulk_task, reconciles)."""
        for pair in pairs:
            pair.update(phase="closing", reason=reason, **({"free": True} if free else {}))
            for order in pair["orders"].values():
                if order["state"] == "prepared":
                    order["state"] = "not_sent"
                    drop_signature(order)  # (never to be sent: 1.154.33, R24)
        try:
            self.keep(pairs)
        except Exception as error:
            # 1.154.76 (an outside audit, P0-3): a disk that fails keeps no order on the book — the removals go out all the same; the
            # records stand as closing in memory, written with the next save that succeeds (an error here stopped every removal)
            why = core.clean_error(error) or type(error).__name__
            LOG.warning("开盘前预挂：撤单前保存 %d 条记录失败（%s），照常撤单", len(pairs), why)
            self.error = f"撤单前记录写不进数据库（{why}）：照常撤单，改为不写记录直接撤（下次启动时按 Predict 核对）"
        return await self.remove_pairs(pairs, patient=patient, deadline_s=deadline_s)

    def bulk_client(self) -> Any:
        """The client the batch withdrawals use: their own (bulk_api), unless the cancel client was put in from outside (the tests)."""
        return self.bulk_api if self.cancel_api is self.cancel_made else self.cancel_api

    def bulk_now(self) -> Any:
        """The client a batch withdrawal goes out on now: bulk_client — or, while that key's cooldown holds a cancel back
        (live.cancel_cooling), one of the mode's further keys' cancel clients, as a window's cancel does (cancel_now). 1.155.10
        (outside audits, 12-04: A R05): more than BULK_MIN_IDS due at one cancel time (one level of every card at the hour: 46)
        went patient on the first key alone and waited its cooldown out — the cancellation loop with them, the next window's
        cancel late by as much — where a further key was ready. The tests' own cancel client: that one."""
        import live
        home = self.bulk_client()
        if home is not self.bulk_api or live.cancel_cooling(home) <= 0:
            return home
        ready = self.more_cancel_ready()  # (1.155.18, P1-01: a further key whose reads cool down can still cancel)
        return ready[0] if ready else home

    def v2_remove_limit(self) -> Any:
        """1.155.38: the removal batch on Predict's new protocol (live.PredictRemoveLimit: 100 at the most) — this controller's own."""
        if self.__dict__.get("_v2_remove_limit") is None:
            import live
            self.__dict__["_v2_remove_limit"] = live.PredictRemoveLimit()
        return self.__dict__["_v2_remove_limit"]

    async def remove_ids(self, client: Any, ids: list[str], v2_ids: set[str], **kw: Any) -> dict:
        """live.remove_in_batches for this mode's ids, each protocol's on its own (1.155.38): the legacy ones as before (POST
        /v1/orders/remove, Predict's measured batch — remove_limit), those of Predict's new protocol under /v2 (remove_predict_batch,
        100 a request at the most — v2_remove_limit), the two side by side and their results merged (the progress shown is the legacy
        one's when both go). No Predict-protocol id among them: the legacy call alone, exactly as before."""
        import live
        new = [i for i in ids if i in v2_ids]
        if not new:
            return await live.remove_in_batches(client, list(ids), self.remove_limit(), **kw)
        legacy = [i for i in ids if i not in v2_ids]
        jobs = [live.remove_in_batches(client, legacy, self.remove_limit(), **kw)] if legacy else []
        jobs.append(live.remove_in_batches(client, new, self.v2_remove_limit(), remover=live.remove_predict_batch,
                                           **{**kw, "progress": None if legacy else kw.get("progress")}))
        return merge_removals(list(await asyncio.gather(*jobs)))

    def v2_reads(self) -> bool:
        """1.155.38: whether the account snapshot reads Predict's new protocol's open orders too (GET /v2/orders) — PREOPEN_PREDICT_PROTOCOL
        on, or a record of that protocol among the ledger's (the switch turned off with its orders still resting: they are read, withdrawn
        and booked as ever: a change of the settings starts the mode afresh, which looks for them in the ledger once)."""
        if getattr(self.settings, "predict_protocol", False):
            return True
        if self.__dict__.get("_v2_seen") is None:
            self.__dict__["_v2_seen"] = any(pair_v2(p) for p in self.ledger.rows.values())
        return bool(self.__dict__["_v2_seen"])

    def remove_limit(self) -> Any:
        """Predict's measured removal batch (live.RemoveLimit): the owner's, kept in its store across restarts; else this controller's own."""
        get = getattr(self.owner, "live_remove_limit", None)
        if callable(get):
            return get()
        if self._remove_limit is None:
            import live
            self._remove_limit = live.RemoveLimit()
        return self._remove_limit

    async def remove_pairs(self, pairs: list[dict], patient: bool | None = None, deadline_s: float | None = None) -> dict:
        """The pairs' resting orders withdrawn in batches (live.remove_in_batches, 1.141.0), the soonest window first; then each
        pair booked (bookkeep) and its final fills read (launch_reconcile). ``patient`` — when there are more than
        BULK_MIN_IDS, unless told — waits out a rate limit and leaves a pair whose order could not be sent to the loop,
        which takes it on in batches again once its retry is due; the few (a window at its cancel time) get one try each,
        their retry the per-window path's, as before."""
        import live
        pairs = sorted(pairs, key=lambda p: (int(p.get("cancel_ms") or p.get("start_ms") or 0), str(p.get("slug") or "")))
        by_id: dict[str, tuple[dict, dict]] = {}
        for pair in pairs:
            for order in pair["orders"].values():
                # (1.155.53: one let go of alone (check_surge) and its last word not read yet is asked for again with the pair's other side: Predict's
                # word that it went taken for false (read_final), its record is read again only after the start)
                if order.get("id") and (order["state"] not in TERMINAL or order["state"] == "removed" and order.get("pulled")):
                    by_id[str(order["id"])] = pair, order
        patient = len(by_id) > BULK_MIN_IDS if patient is None else patient
        for pair, _ in by_id.values():
            pair.setdefault("cancel_sent_ms", self.now())  # the round trip and the lead on the start: /preopen shows them (the cancel time's evidence)

        def answered(removed: list[str], noop: list[str]) -> None:
            touched: dict[str, dict] = {}
            for oid in removed:
                if oid in by_id:
                    pair, order = by_id[oid]
                    # 1.155.57 (an outside audit, 12-30: P1-07): one let go of alone (check_surge) that is removed only now was on the book until
                    # now, whatever Predict said of it then: gone from this moment (noop: it was gone). Left at the first word, its last read
                    # was due at once with the pair's other side filled already: a match of its last seconds shown later was booked nowhere
                    if order["state"] in TERMINAL and not (order["state"] == "removed" and order.get("pulled")):
                        continue  # (1.155.44: another withdrawal of it, or a read of its record, was answered first)
                    self.off_book(order)
                    pair.setdefault("cancel_done_ms", self.now())
                    touched[pair["slug"]] = pair
            try:
                self.keep(list(touched.values()))
            except Exception as error:  # 1.154.76 (an outside audit, P0-3): the next batches go out all the same; the next save writes these
                why = core.clean_error(error) or type(error).__name__
                LOG.warning("开盘前预挂：撤单确认后保存 %d 条记录失败（%s），接着撤", len(touched), why)
                self.error = f"撤单确认后记录写不进数据库（{why}）：接着撤，改为不写记录直接撤（下次启动时按 Predict 核对）"
        slugs = {p["slug"] for p in pairs}
        self.bulk_slugs.update(slugs)
        mark = (self.now(), object())
        if not patient:
            self.asking.update(dict.fromkeys(slugs, mark))  # 1.155.44: sent now, once each (asked_lately)
        limit = self.remove_limit()

        def answer_s(ids: list[str]) -> float | None:
            """1.155.44: how long a one-try batch waits for its answer — CANCEL_ANSWER_S with an order in its last stretch in it; a
            pause's or a card's hold's, hours ahead: live.API_TIMEOUT as before (hundreds of ids may take Predict seconds)."""
            return CANCEL_ANSWER_S if any(i in by_id and self.in_sprint(by_id[i][0]) for i in ids) else None
        result: dict = {"removed": [], "noop": [], "unanswered": [], "failed": [], "left": [], "errors": [], "requests": 0, "limited": 0, "seconds": 0.0}
        # (1.155.14, A2: and a big one the cancellation loop now sends one try each — the status says it, as when it went patient)
        progress: dict | None = {} if by_id and (patient or len(by_id) > BULK_MIN_IDS) else None
        if progress is not None:
            self.bulk_progress = progress  # the status shows the latest one under way
        try:
            if by_id:
                # 1.155.41: the one-try withdrawals (a cancel time's own orders, the last stretch's retry) send up to CANCEL_PARALLEL
                # batches side by side. They went four at a time like the patient ones (BULK_WORKERS — sized when both shared a
                # client): with more than four batches due at one cancel time — every card's windows at the hour — the fifth
                # waited for the first answer, a round trip (0.2–0.6 s) into the two seconds a cancel has before its orders' signed
                # expiry. The key's pacer bounds them as before (a cancel borrows a burst ahead, then keeps the key's pace)
                workers = BULK_WORKERS if patient else min(CANCEL_PARALLEL, max(BULK_WORKERS, -(-len(by_id) // max(1, limit.size()))))
                result = await self.remove_ids(  # (1.155.38: a Predict-protocol record's ids under /v2, the rest as before)
                    self.bulk_now() if patient else self.cancel_now(), list(by_id), {oid for oid, (p, _) in by_id.items() if pair_v2(p)},
                    workers=workers, patient=patient, deadline=time.monotonic() + deadline_s if deadline_s else None,
                    stop=self.owner.stopping.is_set, on_answer=answered, progress=progress, now_ms=self.now,
                    answer_s=None if patient else answer_s)
        finally:
            self.bulk_slugs.subtract(slugs)
            for slug in slugs:
                if self.bulk_slugs[slug] <= 0:
                    del self.bulk_slugs[slug]
                if self.asking.get(slug) is mark:
                    del self.asking[slug]
            save = getattr(self.owner, "live_remove_saved", None)
            if callable(save):
                with contextlib.suppress(Exception):
                    save(limit)
            if progress is not None and self.bulk_progress is progress:
                self.bulk_progress = {}
        if progress is not None:  # done (a withdrawal cut short by the controller's stop leaves no figures)
            # (1.155.10, outside audits, 12-04: A R01 — an id left out of every answer is no "已不在簿上": unknown, apart from Predict's noop)
            self.bulk_last = {"at": self.now(), "orders": len(by_id), "removed": len(result["removed"]),
                              "quiet": len(result["noop"]), "unknown": len(result["unanswered"]), "missed": len(result["failed"]) + len(result["left"]),
                              "requests": result["requests"], "limited": result["limited"], "seconds": result["seconds"]}
        if result["errors"]:
            self.error = result["errors"][-1]
        unsent = set(result["left"])  # never sent: the loop takes them on in batches again; a failed one goes to the per-pair path
        for pair in pairs:
            if result.get("halted") == "refused" and any(str(o.get("id") or "") in unsent for o in pair["orders"].values()):
                pair["bulk_refused"] = int(pair.get("bulk_refused") or 0) + 1  # BULK_REFUSED_MAX of these: one order at a time from then on
            self.bookkeep(pair, save=False)  # closed once nothing is left to cancel; the next try RETRY_MS on, doubling (not every half second)
        try:
            self.keep(pairs)
        except Exception as error:
            # 1.154.76 (an outside audit, P0-3): the removals are out; a save that fails now ends neither the reads of their final
            # fills below nor the reply of the command that asked (it raised out of both: no reply, the fills read by nobody)
            why = core.clean_error(error) or type(error).__name__
            LOG.warning("开盘前预挂：撤单后保存 %d 条记录失败（%s），照常核对成交", len(pairs), why)
            self.error = f"撤单后记录写不进数据库（{why}）：照常核对成交，改为不写记录直接撤（下次启动时按 Predict 核对）"
        for pair in pairs:
            if pair.get("accounted") or pair["slug"] in self.cancelling:
                continue
            if (patient or len(by_id) > BULK_MIN_IDS or result.get("halted") == "limited") and any(str(o.get("id") or "") in unsent for o in pair["orders"].values()):
                # not sent: the loop takes it on in batches again once its retry is due (bulk_task), by its cancel time (try_by).
                # 1.155.14 (an independent re-check of A2): a big withdrawal sent one try each (the cancellation loop's own) too —
                # a 429 there left hundreds unsent, and each got a reconcile of its own: a save and a failed removal apiece in
                # the cooldown, beside the loop's batches taking the same orders on. Nor after a rate limit, whatever the count: a
                # reconcile in the cooldown fails as the batch did (the loop's own withdrawal hands these to bulk_task at once;
                # a window in its last stretch is asked again every SPRINT_MS)
                continue
            if self.now() < self.finals_wait(pair):
                continue  # every order off the book this moment: their final fills are read LATE_FILL_MS on, at the try bookkeep booked (ended) — nothing to do now
            self.launch_reconcile(pair)  # the removed orders' final fills, the unknown ones' hashes: the reservation ends on what they show
        return result

    def wind_down(self, reason: str) -> None:
        """The mode switched off with orders out (1.141.0): nothing new goes out, every resting order is withdrawn in
        batches until none is left — a rate limit waited out, not cut after 12 seconds as before — their final fills are
        read, then the controller stops itself (the owner clears it: LiveBot.preopen_apply)."""
        if not self.winding:
            self.winding, self.winding_since, self.rest_clear_ms = reason, self.now(), 0
            LOG.info("开盘前预挂：%s，撤单收尾中", reason)

    def rest_cleared(self, now_ms: int) -> bool:
        """Winding down: no order of this mode can be on the book (withdrawn, ended, or past its signed expiry) and every
        withdrawn one's final fills are read — or FINALS_WAIT_MS after nothing could rest (the rest read at the next start)."""
        if (self.bulk_task is not None and not self.bulk_task.done()) or self.asides:
            return False
        rows = [p for p in self.ledger.pending() if not p.get("accounted")]
        if any(p["phase"] == "active" or resting_orders(p, now_ms) for p in rows):
            self.rest_clear_ms = 0
            return False
        self.rest_clear_ms = self.rest_clear_ms or now_ms
        unread = any(not order_verified(o) for p in rows for o in p["orders"].values())
        reading = any(key.startswith("cancel:") and not task.done() for key, task in self.settling.items())
        return not (unread or reading) or now_ms - self.rest_clear_ms >= FINALS_WAIT_MS

    def results_awaited(self, now_ms: int) -> int:
        """The windows with fills whose result is still to be booked (awaiting_result)."""
        return len({window_of(p) for p in self.ledger.pending() if awaiting_result(p, now_ms)})  # (1.155.50: rounds, as said — it counted the levels)

    def wound_up(self, now_ms: int) -> bool:
        """Winding down: done once nothing of this mode can rest and the withdrawn orders' fills are read (rest_cleared) —
        and, 1.154.26, no window with fills still waits for its result: the loop goes on settling those as it always did
        (settle_pair on Predict's result), and only then does the controller stop itself."""
        return self.rest_cleared(now_ms) and not self.results_awaited(now_ms)

    def bulk_line(self) -> str:
        """The batch withdrawals, for the status: the one under way (how far), else the last one; the measured batch."""
        pr, last, now = self.bulk_progress, self.bulk_last, self.now()
        parts = []
        if pr.get("total"):
            took = time.monotonic() - float(pr.get("started") or time.monotonic())
            parts.append(f"正在分批撤：已撤 {pr.get('removed', 0)} / {pr['total']} 张" + (f"（{pr['noop']} 张已不在簿上）" if pr.get("noop") else "")
                         + f"，{pr.get('requests', 0)} 个请求、同时 {pr.get('workers', 0)} 个，{took:.0f} 秒"
                         + (f"，限流 {pr['limited']} 次（等冷却结束接着撤）" if pr.get("limited") else ""))
        elif last:
            parts.append(f"上次分批撤 {last['orders']} 张（{when(last['at'], now)}）：撤掉 {last['removed']} 张" + (f"、{last['quiet']} 张已不在簿上" if last.get("quiet") else "")
                         + f"，{last['seconds']:.0f} 秒、{last['requests']} 个请求" + (f"、限流 {last['limited']} 次" if last.get("limited") else "")
                         + (f"；{last['missed']} 张没撤成，稍后接着撤" if last.get("missed") else "")
                         + (f"；{last['unknown']} 张结果未知（Predict 的应答里没有它们），稍后接着撤" if last.get("unknown") else ""))
        if self.winding or not self.alive:
            # Audit PRE-CRASH-WITHDRAW: a crashed controller too — its status's "N 条挂着" counts the active records, which its
            # withdrawal marked closing in memory whether or not a removal went out ("0 条挂着" with every order still up)
            parts.append(f"还可能挂着 {sum(resting_orders(p, now) for p in self.ledger.rows.values())} 张")
        return "批量撤单：" + self.remove_limit().text() + ("；" + "；".join(parts) if parts else "")

    def launch_reconcile(self, pair: dict) -> None:
        key = "cancel:" + pair["slug"]
        if key in self.settling and not self.settling[key].done():
            return
        async def reconcile() -> None:
            async with self.reconcile_gate:
                try:
                    await self.cancel_pair(pair, pair.get("reason") or "撤单状态核对", counted=True)  # (its try counted as booked: see there)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    self.error = core.clean_error(error)
                    # 1.155.14 (an independent re-check of A2): a pass that failed before its booking (a save, a read) keeps no try
                    # past the pair's cancel time while an order of it may rest (try_by: book_due pushed it RETRY_MAX_MS on)
                    pair["retry_ms"] = self.try_by(pair, int(pair.get("retry_ms") or 0))
        self.settling[key] = asyncio.create_task(reconcile(), name=key)

    def book_due(self, pairs: list[dict]) -> None:
        """The closing or unverified pairs whose try has come: each one's next try booked now (bookkeep: a read that hangs
        does not make the loop ask again meanwhile) and its reconcile started. 1.154.27: the bookings written in one
        transaction, not one a pair — a quarter-hour's windows come due together, seven levels each, and every write waits
        for the disk on the event loop (11-18 23:34: twice in ten minutes for more than a tenth of a second, 188 ms once)."""
        booked = []
        try:
            for pair in pairs:
                if self.now() < self.finals_wait(pair):
                    continue  # withdrawn this very pass, every order off the book: nothing to do before their final reads, which its bookkeep booked (ended)
                waiting = self.settling.get("cancel:" + pair["slug"])
                if waiting is not None and not waiting.done():
                    # 1.154.54: its reconcile, started at an earlier try, still waits for its turn (thousands withdrawn at once go
                    # two at a time: reconcile_gate) — nothing of the pair has changed, and launch_reconcile would start nothing.
                    # It used to be booked and written again at every try all the same: 9,000 waiting pairs, each a record in
                    # the pass's transaction every RETRY_MAX_MS. Looked at again that long on; the wait is not a save's worth
                    pair["retry_ms"] = self.try_by(pair, self.now() + RETRY_MAX_MS)  # (1.155.14: by its cancel time, every SPRINT_MS after it)
                    continue
                self.bookkeep(pair, save=False)
                booked.append(pair)
                self.launch_reconcile(pair)  # (a task: it runs after this pass's write)
        finally:
            self.keep(booked)

    def due(self, now_ms: int) -> list[dict]:
        """The pairs the cancellation loop acts on now: active ones at their cancel time (or the mode blocked), and
        closing or unverified ones whose next try has come (bookkeep: RETRY_MS doubling to RETRY_MAX_MS). 1.155.24: and the
        active ones of a card its own loss line stopped — the soonest card_stop_batch of them a pass."""
        blocked = bool(self.withdrawing())  # an operator's stop withdraws the active pairs; not the stop itself (on_stop decides), not an account not verified yet
        stops = self.card_stop_until  # 1.155.24: a card its own loss line stopped — its windows that start before the day's end (card_stopped), the others left resting
        halves = self.card_half  # 1.155.54: ...or on half its size: what is past that half (to_halve)
        small, self.small = self.small, False  # ...and one quoted at half its shares, its card on half no longer (half_over)
        out, stopped = [], []
        self.portion = set()
        soonest = float("inf")  # 1.155.41: the soonest cancel time still ahead (next_cancel_ms: the loop wakes for it, cancel_nap)
        for p in self.ledger.pending():  # (1.154.20: the records not accounted — this runs twice a second)
            if p.get("accounted"):
                continue
            if small and p.get("half"):
                self.small = True
            if p["slug"] in self.placing:
                # 1.154.76 (an outside audit, P0-4): its two requests still out — place_pair withdraws it itself as they are answered
                # (its cancel time, an operator's stop, a side refused). Taken here meanwhile, the withdrawal looked for a side not
                # answered yet by its hash, found nothing and waited its retry: the side answered open a moment later stood on the
                # book till then; or it was removed and the answer wrote it back open; or the pair, deleted for a 429 on both, saved again
                continue
            if p["phase"] != "active":
                if now_ms >= int(p.get("retry_ms") or 0):
                    out.append(p)
            elif now_ms >= p["cancel_ms"] or blocked:
                out.append(p)
            else:
                if p["cancel_ms"] < soonest:
                    soonest = p["cancel_ms"]
                if (stops and int(p["start_ms"]) < stops.get(str(p.get("key") or ""), 0) or halves and self.to_halve(p)
                        or small and p.get("half") and self.half_over(p)):
                    stopped.append(p)
        self.next_cancel_ms = soonest
        # (1.155.44: the next portion once the last one has been answered, as when the loop waited for it: handed out every turn they
        # queued at the key's pace, and a window at its cancel time behind them — six seconds, past its orders' signed expiry)
        if stopped and (self.portion_task is None or self.portion_task.done()):
            # 1.155.24: one round of the batch withdrawal's requests a pass, the soonest window first; the rest at the next
            # passes, half a second apart. A card's whole day taken in one pass (BTC 5-minute stopped at ten in the morning: some
            # 2,000 pairs — 44 requests of 99 ids, four at a time) held this loop for its eleven rounds: seconds in which no other
            # card's window reaching its cancel time was looked at, its orders left to their signed expiry. (The stock cards'
            # hold withdraws the next hour's alone: check_cards.) A far window off the book a few seconds later loses nothing
            stopped.sort(key=lambda p: p["cancel_ms"])
            stopped, rest = stopped[:self.card_stop_batch()], stopped[self.card_stop_batch():]
            if halves and rest:  # 1.155.54: a round is halved whole, in one save (note_halved: it is halved once a trip)
                begun = {window_of(p) for p in stopped if str(p.get("key") or "") in halves}
                stopped += [p for p in rest if window_of(p) in begun]
            self.portion = {p["slug"] for p in stopped}
            out += stopped
        return sorted(out, key=lambda p: p["cancel_ms"])

    def beside(self, work: Any, pairs: list[dict]) -> asyncio.Task:
        """1.155.44 (the read-only audit, P2-004): a withdrawal of the cancellation loop's own as a task beside it. The loop waited for each
        one's answers: a request Predict left unanswered held it for its whole timeout, twelve seconds — the windows reaching their
        cancel time meanwhile were not looked at, nor was one in its last stretch asked again, and their orders stood into the
        start or to their signed expiry. ``pairs``: those the loop goes on with once it has ended (asides_done)."""
        task = asyncio.create_task(work, name="preopen-withdraw")
        self.asides[task] = pairs
        return task

    async def answers(self, *tasks: asyncio.Task) -> None:
        """The loop's wait for the withdrawals it has just begun: till they are answered — as a rule within the wait, and the turn goes
        on with what they left as it always did — but no longer than its sleep would last (cancel_nap: half a second, or till
        the next cancel time). One not answered by then goes on beside the loop; the turn after its end takes it up."""
        if tasks:
            await asyncio.wait(tasks, timeout=max(CANCEL_LOOK_S, self.cancel_nap()))

    def asides_done(self) -> tuple[list[dict], set]:
        """The withdrawals that have ended by now: the pairs of theirs that still have an order out, and the ids a rate limit left
        unsent. One that ended in an error raises it here: the loop ends with it, as it did when it waited for them itself."""
        pairs, left = [], set()
        for task in [t for t in self.asides if t.done()]:
            mine = self.asides.pop(task)
            if not task.cancelled():
                left |= set((task.result() or {}).get("left") or ())
                pairs += [p for p in mine if p["phase"] != "active" and removable_ids(p)]
        return pairs, left

    def asked_lately(self, pair: dict) -> bool:
        """Whether a removal of the pair's orders is out, sent less than SPRINT_MS ago and not answered yet (remove_pairs, one try
        each): not asked for again before that — and then again, whether the first is ever answered or not."""
        mark = self.asking.get(pair["slug"])
        return mark is not None and self.now() - mark[0] < SPRINT_MS

    async def cancel_rest(self) -> None:
        """The cancellation loop's sleep between two turns (cancel_nap) — ended early by the first of its withdrawals under way to
        end: what that one left is the next turn's, at once."""
        if self.asides:
            await asyncio.wait(list(self.asides), timeout=self.cancel_nap(), return_when=asyncio.FIRST_COMPLETED)
        else:
            await asyncio.sleep(self.cancel_nap())  # (1.155.41: half a second, or till the next cancel time when that is sooner)

    def cancel_nap(self) -> float:
        """1.155.41: how long the cancellation loop sleeps before its next turn — CANCEL_TURN_S as ever, cut short to the soonest
        cancel time still ahead among the resting pairs (next_cancel_ms: due notes it every turn, on the walk it makes anyway).
        The loop slept a fixed half second, so a window's removal left at whichever turn came next: anywhere up to half a
        second after its cancel time, a quarter second on average (measured: median 278 ms, with the pre-open mode's own
        work) — an eighth of the two seconds a cancel at 3 s before the start has before its orders' signed expiry at 1 s.
        Now it leaves at its time (median 8 ms: the turn's own work). Only a time that was still ahead when due ran is ever
        waited for — a pair at or past its time is due's to return — so the loop cannot spin; CANCEL_WAKE_MIN_S guards the rest
        (a time reached while the turn worked: the next turn at once). A pair placed during the sleep is seen at the next
        turn, CANCEL_TURN_S on at the most — as before."""
        return min(CANCEL_TURN_S, max(CANCEL_WAKE_MIN_S, (self.next_cancel_ms - self.now()) / 1000))

    def card_stop_batch(self) -> int:
        """How many of a stopped card's pairs the cancellation loop withdraws in one pass (due; 1.155.24): one round of the batch
        withdrawal's requests — BULK_WORKERS of them, each of Predict's measured size (remove_limit), two orders a pair."""
        return BULK_WORKERS * self.remove_limit().size() // 2

    async def details_read(self, home: Any, market_id: str) -> dict:
        """A market's details read for a pair about to be placed, and kept (keep_details) — one read for every level of the window
        that asks while it is out (1.154.60). The levels of a window stand next to each other in the queue, so the workers took
        them up together, each found nothing kept yet, and each read the same market: a new account's first fill, twenty pairs
        at a time, made a read for every second pair where one a window serves (four at a time did the same on a smaller scale).
        A read that fails fails for each of them, as each one's own would have."""
        pending = self.detail_reads.get(market_id)
        if pending is None:
            async def read() -> dict:
                fresh = await self.through(home, lambda api: api.market(market_id))
                self.keep_details(market_id, fresh)
                return fresh
            pending = self.detail_reads[market_id] = asyncio.ensure_future(read())
            pending.add_done_callback(lambda done, key=market_id: (self.detail_reads.pop(key, None), done.cancelled() or done.exception()))
        return await asyncio.shield(pending)  # (one asker cancelled — a stop — does not take the read from the others)

    def place_workers(self) -> int:
        """How many pairs are placed side by side: PLACE_WORKERS, and PLACE_WORKERS_MORE for each further key of the mode's
        (1.154.59: more tokens at once than four pairs' requests can take up), PLACE_WORKERS_MAX at the most. 1.154.60: one for
        every FAST_WORKERS_PER orders a minute where the orders have a pace of their own (FAST_WORKERS_MAX at the most)."""
        usual = min(PLACE_WORKERS_MAX, PLACE_WORKERS + PLACE_WORKERS_MORE * len(self.more))
        return max(usual, min(FAST_WORKERS_MAX, math.ceil(self.trade_pace / FAST_WORKERS_PER))) if self.fast() else usual

    def auto_pending(self) -> bool:
        """Whether the mode waits for Predict's answers to say its key's limits (1.154.64): neither PREOPEN_APP_* given,
        PREOPEN_APP_AUTO on, the key the mode's own — and not at those limits yet."""
        settings = self.settings
        return (not self.fast() and bool(getattr(settings, "app_auto", False)) and not int(settings.app_trading) and not int(settings.app_general)
                and str(getattr(self.owner.config, "preopen_api_key", "") or "") in core.preopen_own_keys(self.owner.config))

    async def auto_limits(self) -> None:
        """Waits for Predict's answers on the mode's key to say both of its limits — an order's or a cancel's (下单撤单: Trading,
        once their window is known: core.bucket_settled) and a listing's probe (General) — AUTO_WAIT_S at the most, then runs
        at them (go_fast). 1.155.10 (outside audits, 12-04: B P1-07): no longer the account snapshot's first page — an order
        read (订单), whose figure is the order reads' own (1.154.98: 4,000 a minute, the orders' Trading 2,000): the first
        placements (after the first snapshot: hold) go at the usual pace, and their answers tell it. Said by neither in that
        time, or the orders' a second's alone (the trade burst): the mode stays at its usual pace (the status says so)."""
        began = time.monotonic()
        while not self.stopped() and time.monotonic() - began < AUTO_WAIT_S:
            if core.preopen_auto_freeze(self.owner.config):
                core.set_predict_rates(self.owner.config)
                self.go_fast()
                return
            await asyncio.sleep(AUTO_LOOK_S)
        self.auto_missed = True
        LOG.warning("开盘前预挂：Predict 的应答 %d 秒内没有报出这把 Key 的限额，照原来的速度跑", int(AUTO_WAIT_S))

    def go_fast(self) -> None:
        """The mode at the limits now in force (core.preopen_paces), as its constructor would have made it had they been known
        then: the paces, the refusals already on the key (refusals_seen: not this pace's to answer), the clients' gates, the
        withdrawn pairs verified side by side, and the placement workers — those beyond the ones started (run) started now.
        The gates are new objects: a request holding the old one's slot releases it there."""
        self.trade_pace, self.read_pace = core.preopen_paces(self.owner.config)
        if not self.fast():
            return
        # 1.154.85 (an outside audit, 11-28): a controller that started at the usual pace (the limits not said yet: auto_limits) had no
        # refusals_seen, and its first fast_watch at these paces took the latest 429 already on the key's pacers — one met at the usual
        # pace, or a controller's before this one — for a refusal of them: the pace cut to its floor (a tenth of it at the $50K tier)
        # for the rest of the process, and the operator told the limits given were wrong. Only those after this moment count, as for a
        # controller started at them (the constructor); one going faster again (fast_watch) keeps what it has seen
        for bucket in ("trade", "read"):
            self.refusals_seen.setdefault(bucket, self.refusal_last(bucket)[0])
        for client in (getattr(self, "api_made", None), self.first_api):
            if client is not None and hasattr(client, "read_gate") and hasattr(client, "gate"):
                reads = self.fast_reads()
                client.read_gate, client.gate = asyncio.Semaphore(reads), asyncio.Semaphore(reads + self.place_workers() * 2)
        self.reconcile_gate = asyncio.Semaphore(self.fast_verify())
        more = self.place_workers() - self.workers_started
        for i in range(max(0, more)):
            self.extra_workers.append(asyncio.create_task(self.placement_worker(), name=f"preopen-place-{self.workers_started + i}"))
        self.workers_started += max(0, more)
        trading, general, _ = core.preopen_app_limits(self.owner.config)
        LOG.info("开盘前预挂：按 Predict 应答里报的限额跑（Trading %d、General %d 次/分钟）：下单撤单和读订单每分钟 %g 次、其他请求 %g 次、同时挂 %d 对",
                 trading, general, self.trade_pace, self.read_pace, self.place_workers())

    def fast(self) -> bool:
        """Whether the mode runs at Predict's real limits (1.154.60): its orders and its reads each paced by themselves on its
        first key (core.preopen_paces — PREOPEN_APP_TRADING_PER_MIN and PREOPEN_APP_GENERAL_PER_MIN given, the key its own)."""
        return bool(getattr(self, "trade_pace", 0) and getattr(self, "read_pace", 0))

    def orders_pace(self) -> float:
        """1.154.97: the pace of this mode's order reads — their own where Predict says them apart from the orders and cancels
        (core.PREDICT_ORDERS_OF), else the orders' (trade_pace): the account snapshot's pages and the withdrawn orders' final reads."""
        return core.PREDICT_ORDERS_OF.get(str(getattr(self.owner.config, "preopen_api_key", "") or ""), 0.0) or self.trade_pace

    def orders_apart(self) -> bool:
        """Whether this mode's order reads take their tokens from a pacer of their own — as the requests go (core.predict_pacer_for:
        the key's order reads have a pace of theirs, PREDICT_ORDERS_OF), whatever that pace is. 1.155.22: the status took them apart
        only when that pace differed from the orders' (orders_pace() != trade_pace) — at Predict's 4,000 for both, 1,600 each here,
        12-10 18:07 /preopen said "下单、撤单和读订单 0 次" for a minute in which the key sent 757 of them (its own /diag: 812 reads)."""
        return bool(core.PREDICT_ORDERS_OF.get(str(getattr(self.owner.config, "preopen_api_key", "") or "")))

    def trade_words(self) -> str:
        """What the orders' bucket holds, said: the order reads too unless they have a pacer of their own (1.154.97; orders_apart)."""
        return "下单和撤单" if self.orders_apart() else "下单、撤单和读订单"

    def fast_reads(self) -> int:
        """Reads in flight at once on the mode's low client and the fresh listings' (PredictApi.READ_PARALLEL where not fast) — by
        the larger of the two paces (1.154.63: the order reads among them go by the Trading one)."""
        return min(FAST_READS_MAX, max(3, math.ceil(max(self.read_pace, self.orders_pace()) / FAST_READS_PER))) if self.fast() else 3

    def fast_verify(self) -> int:
        """Withdrawn pairs whose final fills are read side by side (reconcile_gate): two, or what the pace of those reads carries
        — the Trading bucket's (1.154.63: an order read is Predict's Trading, core.predict_trading)."""
        return min(FAST_VERIFY_MAX, max(2, math.ceil(self.orders_pace() / FAST_VERIFY_PER))) if self.fast() else 2  # (1.154.97: their own pace)

    def reread_batch(self) -> int:
        """Known windows re-read in a discovery pass (reread_known): DISCOVER_READS, or FAST_REREAD_SHARE of what the reads'
        pace gives in a poll's time."""
        return max(DISCOVER_READS, int(self.read_pace / 60.0 * float(self.settings.poll) * FAST_REREAD_SHARE)) if self.fast() else DISCOVER_READS

    def reread_queue_max(self) -> int:
        """The levels waiting in the queue up to which the known windows are still re-read (REREAD_QUEUE_MAX, 1.154.2): more
        where more pairs are placed side by side — the queue empties that much faster."""
        return max(REREAD_QUEUE_MAX, FAST_QUEUE_PER_WORKER * self.place_workers()) if self.fast() else REREAD_QUEUE_MAX

    def account_page_s(self) -> float:
        """The account snapshot's pace a page: ACCOUNT_PAGE_S — less where its pages' pace is a thousand and more (FAST_PAGE_S at
        the least): the fills the snapshot shows, and what the placements are held against, are that much fresher. Its pages
        are order reads: the Trading bucket's pace (1.154.63)."""
        pace = self.orders_pace()  # (1.154.97: the order reads' own, where Predict says them apart)
        return max(FAST_PAGE_S, ACCOUNT_PAGE_S * 220.0 / pace) if self.fast() and pace > 220.0 else ACCOUNT_PAGE_S

    def refusal_last(self, bucket: str) -> tuple[float, int]:
        """(when, what the bucket had let through in the minute before) of the latest 429 on the mode's first key in ``bucket``
        ("trade": its orders and cancels; "read": everything else) — core.PredictPacer.note_429; (0.0, 0) with none."""
        key = str(getattr(self.api, "api_key", "") or "")
        pacer = (core.PREDICT_TRADE_PACERS if bucket == "trade" else core.PREDICT_PACERS).get(key) if key else None
        return (float(pacer.limits[-1][0]), int(pacer.limits[-1][1])) if pacer is not None and pacer.limits else (0.0, 0)

    def fast_watch(self) -> None:
        """Predict refusing a request while the mode runs at the limits given (1.154.60), looked for as the loop goes round:
        that bucket's pace is cut to what Predict did let through (core.preopen_refused) and the cut is said. The limits are
        an app's and the bot's other keys count in them: a mode that went on at figures Predict does not go by — another
        app's page, a tier that moved — would keep the app's minute full, and the model trader's and the rule taker's
        requests would be refused with its own."""
        if not self.fast():
            return
        try:  # (never the cancellation loop's problem — that loop withdraws the orders at their time: a failure here is logged, no more)
            for bucket, name in (("read", "读市场、分类等其他请求"), ("trade", self.trade_words())):
                at, sent = self.refusal_last(bucket)
                if at <= self.refusals_seen.get(bucket, 0.0):
                    continue
                self.refusals_seen[bucket] = at
                cut = core.preopen_refused(self.owner.config, bucket, sent)
                if cut is None:
                    continue  # (the same episode as the last cut: Predict's minute still full)
                before, after = cut
                self.trade_pace, self.read_pace = core.preopen_paces(self.owner.config)
                limits = f"Trading {self.settings.app_trading} / General {self.settings.app_general}"
                if after < before:
                    LOG.warning("开盘前预挂：Predict 拒绝了请求（429），%s的节拍从每分钟 %g 次降到 %g 次（被拒前 60 秒放行 %d 次）", name, before, after, sent)
                    self.notify(f"⚠️ 开盘前预挂：按后台限额跑时被 Predict 拒绝了（429）——{name}在被拒前的 60 秒发了 {sent} 次，节拍已从每分钟 {before:g} 次自动降到 {after:g} 次。"
                                f"填的限额（{limits}）可能不是预挂这把 Key 所在 App 的，或者交易量档位变了：到 Predict 后台的 Rate limits 页核对一下，"
                                f"改“Predict 限额”那两项。降下来的速度会一直保持到改这两项或重启", key=f"preopen:cut:{bucket}:{after:g}")
                else:
                    LOG.warning("开盘前预挂：Predict 拒绝了请求（429），%s的节拍已经是最低的每分钟 %g 次", name, after)
                    self.notify(f"⚠️ 开盘前预挂：{name}已经降到最低的每分钟 {after:g} 次，仍被 Predict 拒绝（429）——填的限额（{limits}）对这把 Key 不成立。"
                                f"把“Predict 限额”那两项改成 0（不填），预挂就回到原来的方式", key=f"preopen:cut:{bucket}:floor")
            key = str(getattr(self.owner.config, "preopen_api_key", "") or "")
            if core.preopen_orders_pace(self.owner.config) != core.PREDICT_ORDERS_OF.get(key, 0.0):
                # 1.154.97: the order reads' own pace came (Predict's answers said their group apart), moved, or went (a 429 on them)
                core.set_predict_rates(self.owner.config)
                self.go_fast()
                LOG.info("开盘前预挂：读订单的节拍改为每分钟 %g 次（下单撤单 %g 次）", self.orders_pace(), self.trade_pace)
            paces = core.preopen_paces(self.owner.config)
            if all(paces) and paces != (self.trade_pace, self.read_pace):
                # 1.154.66: the paces moved without a refusal — the bot's other keys' answers came in (a fresh process: seconds after
                # the start), and those of other apps need no room kept here (core.preopen_paces): the mode runs at them now
                before = (self.trade_pace, self.read_pace)
                core.set_predict_rates(self.owner.config)
                self.go_fast()
                LOG.info("开盘前预挂：节拍从 %g / %g 改为 %g / %g（别的 Key 报的限额到了：不同 App 的不再预留份额）", *before, self.trade_pace, self.read_pace)
        except Exception as error:
            LOG.warning("开盘前预挂：被拒绝后的降速没做成：%s", core.clean_error(error) or type(error).__name__)

    def cut_line(self) -> str:
        """The status's words on paces Predict's refusals have cut (fast_watch), "" with none."""
        if not self.fast():
            return ""
        whole = core.preopen_paces(self.owner.config, whole=True)
        cut = [f"{name}从每分钟 {full:g} 次降到 {now:g} 次" for name, full, now in ((self.trade_words(), whole[0], self.trade_pace), ("其他请求", whole[1], self.read_pace)) if now < full]
        return ("⚠️ 被 Predict 拒绝过（429），已自动降速：" + "、".join(cut) + "——填的限额可能不是这把 Key 所在 App 的，或档位变了；核对后改那两项，或重启后恢复；") if cut else ""

    def file_wait(self, ms: int) -> int:
        """How long a candidate held back waits on the side (``ms`` otherwise): while the ledger cannot be written, to just past the
        file's next try — 0.6 s after a first refusal, further apart as the tries are (write_again)."""
        return min(ms, max(0, self.write_again_ms - self.now()) + 100) if self.unwritten_ms else ms

    async def placement_worker(self) -> None:
        while not self.stopped():
            _, _, c = await self.queue.get()
            self.placing.add(c["slug"])
            wait = 0
            try:
                got = await self.place_pair(c)
                if got == "balance":
                    wait = BALANCE_RETRY_MS  # 1.154.83: held for the balance — the account snapshot comes every half minute or so
                elif got == "held":
                    # (held for the rule taker's seconds: parked for all of them and placed as they end — not tried again every
                    # HOLD_RETRY_MS meanwhile, the whole backlog through the workers each time)
                    left = self.yielding()
                    wait = self.file_wait(int(left * 1000) + 100 if left > 0 else HOLD_RETRY_MS)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if isinstance(error, sqlite3.Error) and self.unwritten_ms:
                    # 1.155.46 (P1-005): its first save refused (place_pair: nothing sent, wrote has told what there is to tell) — a lock
                    # that a write waited out before is refused now: not half a minute behind for it
                    LOG.warning("开盘前挂单 %s：记录写不进数据库，先不发", c["slug"])
                    wait = self.file_wait(ERROR_RETRY_MS)
                else:
                    self.error = core.clean_error(error) or type(error).__name__
                    LOG.warning("开盘前挂单失败 %s：%s", c["slug"], self.error)
                    wait = ERROR_RETRY_MS
            finally:
                self.placing.discard(c["slug"])
                if wait and not self.stopped():  # still queued: placed again later (unpark), the window not read again meanwhile
                    self.parked[c["slug"]] = (self.now() + wait, c)
                else:
                    self.queued.discard(c["slug"])
                self.queue.task_done()

    def unpark(self) -> None:
        """The held candidates whose wait is over go back on the queue (the soonest first); one whose window is too close
        to its start is dropped, as the discovery would not take it either."""
        for slug, (at, c) in list(self.parked.items()):
            if c["start_ms"] - self.now() < self.settings.timing(str(c.get("key") or "")).entry_cutoff * 1000:
                del self.parked[slug]
                self.queued.discard(slug)
            elif self.now() >= at:
                del self.parked[slug]
                c.pop("deep_wait", None)  # (1.154.94: its wait over; held again later, it is held as any other)
                self.queue.put_nowait((queue_rank(c), c["slug"], c))

    async def account_loop(self) -> None:
        """The account snapshot (the open orders, the fills they show, the balance) every poll, on its own: the discovery
        and the refreshes, however long they take, never let it go stale (a stale snapshot holds every placement)."""
        while not self.stopped():
            started, failed = time.monotonic(), False
            try:
                if not self.blocked():
                    await self.account()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                failed = True
                self.error = core.clean_error(error) or type(error).__name__
                LOG.warning("开盘前账户快照：%s", self.error)
            await asyncio.sleep(self.account_wait(time.monotonic() - started, failed))

    def poll_wait(self) -> float:
        """Seconds to the next discovery: FAST_POLL_S while a card's next listing is expected — a cycle after its last one
        seen, LISTING_EARLY_MS before to LISTING_LATE_MS after (or until it is seen) — else the poll setting."""
        if self.sprinting():
            return FAST_POLL_S
        return min(LISTING_PROBE_S, float(self.settings.poll))  # the listings probed every LISTING_PROBE_S; the older windows re-read at the poll's pace (discovery_loop)

    def sprinting(self) -> bool:
        """Whether a card's next listing is expected about now (poll_wait: the discovery probes every FAST_POLL_S; the speed test
        begins no step meanwhile)."""
        now = self.now()
        for key, at in self.listed_at.items():
            due = at + cycle_ms(key)
            if due - LISTING_EARLY_MS <= now <= due + LISTING_LATE_MS:
                return True
        lead = self.sprint_lead_ms()
        for entered in self.awaiting.values():  # 1.133.1: a card's next window in the range and not listed yet — Predict lists it about a minute after it enters (11-06: 85 s), whatever the last listing's time
            if lead <= now - entered <= lead + LISTING_LATE_MS:  # 1.154.0: from SPRINT_EARLY_MS before the soonest recent listing delay
                return True
        return False

    def pace_line(self) -> str:
        """The key this mode's requests go out on and its pace (1.154.0): what /preopen says of the budget it shares or has alone.
        1.154.57: the key's own pace where it has one (PREOPEN_RATE_PER_MIN) — and that the setting does nothing where the
        mode has no key to itself."""
        own = bool(getattr(self.owner.config, "preopen_api_key", ""))
        per_min = float(getattr(self.owner.config, "predict_rate_per_min", 0) or 0)
        mine, asked = core.preopen_own_rate(self.owner.config), float(getattr(self.owner.config, "preopen_rate_per_min", 0) or 0)
        trading, general, whose = core.preopen_app_limits(self.owner.config)
        if self.fast() and core.PREDICT_PACING:  # 1.154.60: by Predict's own two buckets
            return ("用预挂自己的 API Key（PREOPEN_API_KEY），"
                    + (f"按 Predict 应答里报的这把 Key 的限额自动跑（Trading {trading}、General {general} 次/分钟；“Predict 限额”两项没填，PREOPEN_APP_AUTO）："
                       if whose == "自动" else f"按 Predict 后台给这个 App 的限额跑（Trading {trading}、General {general} 次/分钟，PREOPEN_APP_*"
                       # 1.154.67: a figure given above what the key's answers say goes by theirs (core.preopen_app_capped)
                       + "".join(f"；填的 {name} {mine} 比 Predict 报的大，按报的 {said}" for name, mine, said in core.preopen_app_capped(self.owner.config))
                       + "）：")
                    + (f"下单和撤单每分钟最多 {self.trade_pace:g} 次、读订单另算最多 {self.orders_pace():g} 次（Predict 报的读订单限额 "
                       f"{core.predict_group_said(str(getattr(self.owner.config, 'preopen_api_key', '') or ''), '订单')} 用到 {core.PREOPEN_APP_SHARE:.0%}、扣掉下单撤单的），"
                       if self.orders_apart() else f"下单、撤单和读订单每分钟最多 {self.trade_pace:g} 次，")
                    + f"其他请求（市场、分类、登录）最多 {self.read_pace:g} 次——各用到限额的 {core.PREOPEN_APP_SHARE:.0%}，再扣掉机器人别的 Key 可能用的份额；"
                    + ("" if not (loose := core.preopen_writes_uncapped(self.owner.config)) else
                       f"Predict 报的下单撤单 {loose[1]} 不是每分钟的上限（这把 Key 一分钟里被放行过 {loose[0]} 张下单、近 1 小时没被拒），按填的 Trading 跑，一被拒就退回；")
                    # 1.154.98: the orders' answers said a second's limit — Predict's trade burst — not held to as a minute's (core.predict_said_limits)
                    + ("" if not (burst := core.predict_burst_said(str(getattr(self.owner.config, "preopen_api_key", "") or ""))) else
                       f"Predict 应答里下单撤单报的 {burst[0]} 是{core.burst_span(burst[1])}的突发上限、不是每分钟的，不拿它压填的 Trading；")
                    + f"同时挂 {self.place_workers()} 对、同时核对 {self.fast_verify()} 对；" + self.cut_line() + self.borrow_line())
        trading, general = int(self.settings.app_trading), int(self.settings.app_general)
        waiting = self.auto_task is not None and not self.auto_task.done()  # (auto_limits under way: run started it)
        limits = ((("——Predict 的应答没有报出这把 Key 的限额，照原来的速度" if self.auto_missed
                    else "——等 Predict 的应答报出这把 Key 的限额（启动后几秒），之后自动提速") if (waiting or self.auto_missed) and self.auto_pending() and core.PREDICT_PACING else "")
                  if not (trading or general) or self.fast()
                  # (1.154.62: one of the two saved alone — kept, not in force)
                  else f"——“Predict 限额”只填了 {'Trading' if trading else 'General'}，还差 {'General' if trading else 'Trading'}：两项都填了才生效" if not (trading and general)
                  else "——PREOPEN_APP_*（Predict 后台的限额）填了但没起作用：预挂没有自己单独的 Key")
        pace = ("不节流" if not ((mine or per_min) and core.PREDICT_PACING)
                else f"每分钟最多 {mine:g} 次（PREOPEN_RATE_PER_MIN：只管预挂这把 Key，别的 Key {f'仍是 {per_min:g}' if per_min else '不节流'}；读等节拍、下单撤单优先）" if mine
                else f"每分钟最多 {per_min:g} 次（PREDICT_RATE_PER_MIN，读等节拍、下单撤单优先）"
                + (f"——PREOPEN_RATE_PER_MIN={asked:g} 没起作用：预挂没有自己单独的 Key（PREOPEN_API_KEY 没填，或和主 Key、盘口 Key、规则吃单 Key 是同一把）" if asked else ""))
        keys = (f"用预挂自己的 {1 + len(self.more)} 把 API Key（PREOPEN_API_KEY 和 PREOPEN_API_KEYS 的 {len(self.more)} 把：第一把没有名额时依次用后面的，各有各的额度），" if own and self.more
                else "用预挂自己的 API Key（PREOPEN_API_KEY），" if own
                else f"和原策略、盘口共用一个 API Key，另有 PREOPEN_API_KEYS 的 {len(self.more)} 把，" if self.more else "和原策略、盘口共用一个 API Key，")
        return keys + f"请求{pace}{limits}；" + self.borrow_line()

    def placed_since(self, since_ms: int) -> list[str]:
        """The windows of the orders Predict accepted since ``since_ms`` — one entry an order, the newest first."""
        out = []
        for at, window in reversed(self.placed_at):
            if at < since_ms:
                break
            out.append(window)
        return out

    def note_speed(self, now: int) -> None:
        """The fastest minute since the start, kept (speed_line): the orders accepted in the last 60 seconds, looked at as the
        loop goes round."""
        count = len(self.placed_since(now - 60_000))
        if count > self.fastest[0]:
            self.fastest = (count, now)
            # 1.154.97: the most orders Predict took on the mode's key in a minute, for its paces (core.preopen_writes_uncapped) — the key's
            # alone (no further key of the mode's to place on: their orders would be among these), kept for the next start too, at most
            # every WRITES_KEEP_MS while it climbs
            key = str(getattr(self.owner.config, "preopen_api_key", "") or "")
            if not self.more and core.note_writes_taken(key, count, now) and now - self.taken_kept_ms >= WRITES_KEEP_MS:
                self.taken_kept_ms = now
                with contextlib.suppress(Exception):
                    self.ledger.kept("writes_taken", {"key": key_digest(key), "count": count, "at": now})

    def speed_line(self, pairs_left: int = 0) -> str:
        """The status's line on how fast the mode quotes (1.154.57 — "怎么测试速度，看看最多可以挂多少"): the orders Predict
        accepted in the last minute and the last ten (the windows they were for), and the fastest minute since the start;
        how much of its key's pace the last minute used — only a key at its pace is bounded by it, and only then does a
        higher pace show anything (PREOPEN_RATE_PER_MIN, a step at a time); the 429s on the key, and how many requests the
        key had let through in the minute before the one that began the last run of them (where Predict's limit was met:
        those right after a cooldown say nothing of it); what Predict's own answers say of the limit (core.note_limit_headers);
        and how long the listed levels not quoted yet take at the last minute's speed (``pairs_left``: unplaced's)."""
        now = self.now()
        self.note_speed(now)
        span = min(SPEED_SPAN_MS, max(60_000, now - self.started_ms))
        minute, lately = self.placed_since(now - 60_000), self.placed_since(now - span)
        minutes = span / 60_000
        parts = [f"最近 1 分钟挂上 {len(minute)} 张单"]
        if lately and minutes >= 1.5:
            parts.append(f"最近 {minutes:.0f} 分钟 {len(lately)} 张、{len(set(lately))} 场（每分钟 {len(lately) / minutes:.0f} 张 ≈ {len(set(lately)) / minutes:.1f} 场）")
        if self.fastest[0]:
            parts.append(f"本次启动后最快的一分钟 {self.fastest[0]} 张（{day_hms(self.fastest[1], now)}）")
        key = str(getattr(self.api, "api_key", "") or "")
        pacer = core.PREDICT_PACERS.get(key)
        own = bool(key) and key != str(getattr(self.owner.config, "predict_api_key", "") or "")
        name = "预挂专用 Key " if own else "主 Key（和原策略共用）"
        if pacer is not None:
            used, pace = pacer.last_minute(), float(pacer.per_min) if core.PREDICT_PACING else 0.0
            waited, seconds = pacer.waited_last()
            trade = core.PREDICT_TRADE_PACERS.get(key) if self.fast() else None
            if self.fast() and pace > 0:  # 1.154.60: Predict's two buckets, each against its own pace
                sent = trade.last_minute() if trade is not None else 0
                full = lambda n, most: "，跑满了" if n >= SPEED_FULL * most else ""
                reads = (core.PREDICT_ORDERS_PACERS.get(key) or core.PredictPacer(self.orders_pace())) if self.orders_apart() else None  # (1.154.97: apart; 1.155.22: whatever their pace — a pacer not made yet: none read)
                usage = (f"{name}最近 1 分钟：{self.trade_words()} {sent} 次（节拍每分钟 {self.trade_pace:g}{full(sent, self.trade_pace)}）、"
                         + (f"读订单 {reads.last_minute()} 次（节拍 {self.orders_pace():g}{full(reads.last_minute(), self.orders_pace())}）、" if reads is not None else "")
                         + f"其他请求 {used} 次（节拍 {pace:g}{full(used, pace)}）")
            elif pace <= 0:
                usage = f"{name}最近 1 分钟发出 {used} 次请求（不节流）"
            elif used >= SPEED_FULL * pace:
                usage = (f"{name}最近 1 分钟发出 {used} 次请求、节拍每分钟 {pace:g} 次——用满了" + (f"（{waited} 次请求排队等节拍，共等 {seconds:.0f} 秒）" if waited else "")
                         + "：现在的速度就是这个节拍下的上限")
            else:
                usage = (f"{name}最近 1 分钟发出 {used} 次请求、节拍每分钟 {pace:g} 次——没用满（{used / pace:.0%}）：现在没有那么多要发的，"
                         "这时调高节拍看不出区别，要测上限得等有一批单在补挂的时候")
            if self.speed_task is not None and not self.speed_task.done():
                usage += "（正在测速：里面有测速的读请求）"
            if self.more:
                usage += "；预挂另外的 Key：" + "、".join(self.more_usage())
            if lent := self.lent_last():
                usage += f"；另借规则吃单的 Key 走了 {lent} 次"
            parts.append(usage)
            # (the orders' bucket's too — 1.155.10, outside audits, 12-04: B P2-01 — and the order reads' own, where they had one: a 429
            # on an order read is noted on the pacer it took its token from, and the count said 0 while the reads were refused)
            readers = core.PREDICT_ORDERS_PACERS.get(key)
            mono, hits = time.monotonic(), sorted([*pacer.limits, *(trade.limits if trade is not None else ()), *(readers.limits if readers is not None else ())])
            # (the list full: its first entry may be from the middle of a run whose beginning was dropped — not taken for one)
            firsts, before = [], hits[0][0] if hits and len(hits) == pacer.limits.maxlen else float("-inf")
            for at, count in hits:
                if at - before > SPEED_EPISODE_S:
                    firsts.append(count)
                before = at
            day = [count for at, count in hits if at >= mono - 86400]
            parts.append(f"被拒绝（429）：最近 10 分钟 {sum(1 for at, _ in hits if at >= mono - 600)} 次、24 小时 {len(day)} 次"
                         + (f"，最近一轮是这把 Key 一分钟内发到第 {firsts[-1]} 次请求时开始被拒的——Predict 给它的上限就在这附近，节拍要设得比它低" if day and firsts else ""))
        # 1.154.61: by the kind of request, beside the bot's own counts — and, for the mode's own key, what to set (PREOPEN_APP_*);
        # the headers as they came where none carried the figures
        # (1.154.64: running at Predict's own, or waiting for them — nothing to suggest)
        auto = core.preopen_app_limits(self.owner.config)[2] == "自动" or self.auto_pending()
        if said := core.predict_buckets_line(key, (int(self.settings.app_trading), int(self.settings.app_general)) if own and not auto else None) or core.predict_limits_said(key):
            parts.append(said)
        if pairs_left and minute:
            parts.append(f"照最近一分钟的速度，已发布未挂的 {pairs_left} 档（{2 * pairs_left} 张单）还要约 {max(1, round(2 * pairs_left / len(minute)))} 分钟")
        return "\n速度：" + "；".join(parts)

    # --- /preopen 测速 (1.154.58): where Predict's limit for the mode's key really lies ---------------------------------------
    def speed_key(self) -> str:
        return str(getattr(self.api, "api_key", "") or "")

    def speed_refusal(self) -> str:
        """Why the speed test cannot run now ("" when it can): it drives a key until Predict refuses a request, so only a key
        that is the mode's alone; it sets each step's speed by the pacer; and it needs something to read."""
        if self.stopped() or not self.alive:
            return "预挂模式正在停止"
        if self.winding:
            return f"预挂在收尾中（{self.winding}）"
        key, c = self.speed_key(), self.owner.config
        if not key or key in {str(getattr(c, name, "") or "") for name in ("predict_api_key", "predict_book_api_key", "rule_api_key")}:
            return ("预挂没有自己单独的 Key（PREOPEN_API_KEY 没填，或和主 Key、盘口 Key、规则吃单 Key 是同一把）——测速要把一把 Key 顶到被 Predict 拒绝一次，"
                    "和原策略、盘口或规则吃单共用的 Key 不测")
        if not core.PREDICT_PACING:
            return "请求节流关着（PREDICT_PACING=off）——测速靠节流来定每一档的速度"
        if self.fast():
            return (f"预挂已经按 Predict 后台的限额在跑（PREOPEN_APP_*：下单、撤单和读订单每分钟 {self.trade_pace:g} 次，其他请求 {self.read_pace:g} 次）——上限后台写着，"
                    f"测速只测到每分钟 {SPEED_TEST_STEPS[-1]} 次读取，用不上了")
        if self.speed_target() is None:
            return "预挂现在没有挂着的单、也没读过市场，没有可以拿来读的东西；等挂上单再测"
        return ""

    def speed_target(self) -> tuple[bool, str] | None:
        """What the test's reads ask for, (signed, path): one of the mode's own resting orders — the kind of read its final reads
        are (GET /orders/{hash}), of the window farthest ahead, which rests longest — else a market it has read
        (GET /markets/{id}); None with neither."""
        best = None
        for pair in self.ledger.pending():
            if pair["phase"] == "active" and (best is None or pair["start_ms"] > best["start_ms"]) \
                    and any(o.get("hash") and o["state"] == "open" for o in pair["orders"].values()):
                best = pair
        if best is not None:
            digest = next(o["hash"] for o in best["orders"].values() if o.get("hash") and o["state"] == "open")
            return True, f"/orders/{core.path_seg(digest)}"
        mid = next(reversed(self.details), None) if self.details else None
        return (False, f"/markets/{core.path_seg(mid)}") if mid else None

    def speed_client(self) -> Any:
        """The client the test's reads go out on: the mode's key; a cooldown of its own — Predict's refusal of one of its
        reads stops no request of the mode's; the mode's sign-in; and, on the key's pace, behind every request of the mode's
        (low, and SPEED_TEST_LEAVE more left in the bucket)."""
        if self.speed_api is None:
            import live
            client = safe_api(live.API_BASES[self.owner.config.live_chain], self.speed_key(), self.owner.live.wallet)
            client.low, client.leave = True, SPEED_TEST_LEAVE
            client.read_gate, client.gate = asyncio.Semaphore(SPEED_TEST_WORKERS), asyncio.Semaphore(SPEED_TEST_WORKERS + 2)
            client.jwt, client.jwt_exp, client.jwt_at = (getattr(self.api, "jwt", "") or "", getattr(self.api, "jwt_exp", 0) or 0,
                                                         getattr(self.api, "jwt_at", 0.0) or 0.0)
            self.speed_api = client
        return self.speed_api

    def speed_moments(self, now: int, ahead_ms: int) -> list[int]:
        """The mode's moments a refusal's cooldown must not meet, from SPEED_TEST_AFTER_S ago to ``ahead_ms`` on, in order: the
        cancel time of each pair that rests, each card's last listing seen, and its coming ones — a cycle after that, and on
        by cycles (a card whose listing is overdue is not listing now: the discovery does not sprint for it either)."""
        since, until = now - int(SPEED_TEST_AFTER_S * 1000), now + ahead_ms
        out = {int(p.get("cancel_ms") or 0) for p in self.ledger.pending() if p["phase"] == "active" and since <= int(p.get("cancel_ms") or 0) <= until}
        for key, at in self.listed_at.items():
            if key not in self.settings.markets:
                continue
            if at >= since:
                out.add(int(at))  # (the listing just seen: its orders are going out)
            cycle = max(60_000, cycle_ms(key))
            due = at + cycle
            if due >= since:
                while due <= until:
                    out.add(due)
                    due += cycle
        return sorted(out)

    def speed_free_at(self, now: int, need_s: float) -> int:
        """The soonest ms, from ``now``, at which a step of ``need_s`` can begin: none of the mode's moments (speed_moments)
        from SPEED_TEST_AFTER_S before it to SPEED_TEST_CLEAR_S after its end."""
        after, need = int(SPEED_TEST_AFTER_S * 1000), int((need_s + SPEED_TEST_CLEAR_S) * 1000)
        start = now
        for moment in self.speed_moments(now, int(SPEED_TEST_WAIT_S * 1000) + need):
            if moment < start - after:
                continue
            if moment > start + need:
                break
            start = moment + after + 1
        return start

    def speed_room(self, now: int) -> float:
        """Seconds the longest stretch between the mode's moments of the next SPEED_TEST_WAIT_S leaves for a step, its margins
        taken off (SPEED_TEST_AFTER_S after a moment, SPEED_TEST_CLEAR_S before the next): what a step can last at the most."""
        after, clear, end = int(SPEED_TEST_AFTER_S * 1000), int(SPEED_TEST_CLEAR_S * 1000), now + int(SPEED_TEST_WAIT_S * 1000)
        best, start = 0, now
        for moment in self.speed_moments(now, end - now):
            best = max(best, moment - clear - start)
            start = max(start, moment + after)
        return max(best, end - start) / 1000.0

    async def speed_wait(self, need_s: float) -> str:
        """Waits for a stretch a step fits in: none of the mode's moments near (speed_free_at), no listing expected about now
        (sprinting), no cooldown, and the rule taker neither at its seconds nor due within the step (the bot's rules_clear).
        "" when one begins now; else why none came in SPEED_TEST_WAIT_S, or that the mode is stopping."""
        began = time.monotonic()
        clear = getattr(self.owner, "rules_clear", None)
        while not self.stopped():
            now = self.now()
            at = self.speed_free_at(now, need_s)
            rules = not callable(clear) or bool(clear(need_s + SPEED_TEST_CLEAR_S))
            what = ("" if at > now else "新场次正要发布" if self.sprinting() else "这把 Key 在限流冷却中" if self.cooldown()
                    else "" if rules else "规则吃单在抢单时段")
            if at <= now and not what:
                return ""
            what = what or "撤单 / 新场次发布的时刻"
            if time.monotonic() - began >= SPEED_TEST_WAIT_S:
                return f"等了 {SPEED_TEST_WAIT_S / 60:.0f} 分钟都没有等到能跑一档的空档（一直碰上：{what}），先停在这里；过了这段时间再发 /preopen 测速"
            self.speed_state["note"] = (f"等空档——避开{what}" + (f"，约 {max(1, round((at - now) / 1000))} 秒后开始" if at > now else "")
                                        + f"；下一档每分钟 {self.speed_state.get('next', 0)} 次")
            await asyncio.sleep(max(0.05, min(2.0, (at - now) / 1000 if at > now else 2.0, SPEED_TEST_TICK_S * 8)))
        return "预挂模式停止了"

    async def speed_reader(self, client: Any, signed: bool, path: str, run: dict) -> None:
        """One of a step's readers: the read again and again while the step runs, each one taking the key's token behind the
        mode's own requests. A 429 ends the step (and says it was a read of the test's that met it), as does this client's
        cooldown after one; a read that fails otherwise is counted — SPEED_TEST_FAILS of them end the step."""
        import live
        while run["on"]:
            try:
                await (client.authed("GET", path) if signed else client.call("GET", path))
                run["sent"] += 1
            except asyncio.CancelledError:
                raise
            except Exception as error:
                status, text = live.http_status(error), core.clean_error(error) or type(error).__name__
                if status == 429 or "限流冷却中" in text:
                    run["by"] = run["by"] or "测速的读请求"
                    run["on"] = False
                elif status == 404 or (not status and "应答不是已确认成功" in text):  # (Predict no longer knows that order, or says no to the
                    run["sent"] += 1                                             #  read: answered all the same, and counted by its limiter)
                else:
                    run["fails"] += 1
                    run["fail"] = text
                    if run["fails"] >= SPEED_TEST_FAILS:
                        run["on"] = False
                    await asyncio.sleep(0.2)

    def speed_others(self, pacer: Any) -> list[tuple[str, Any]]:
        """The bot's other keys by name, each with its pacer — the bot's own, the orderbook feed's, the rule taker's: those
        configured, that have sent anything, and are not the key under test (a key under two names once)."""
        c, out, seen = self.owner.config, [], {id(pacer)}
        named = [(name, str(getattr(c, attr, "") or "")) for name, attr in (("主 Key", "predict_api_key"), ("盘口 Key", "predict_book_api_key"), ("规则吃单 Key", "rule_api_key"))]
        named += [(f"预挂第 {i + 2} 把 Key", str(getattr(client, "api_key", "") or "")) for i, client in enumerate(self.more)]  # (1.154.59)
        for name, key in named:
            other = core.PREDICT_PACERS.get(key) if key else None
            if other is not None and id(other) not in seen:
                seen.add(id(other))
                out.append((name, other))
        return out

    def speed_counts(self, pacer: Any, moment: float) -> dict:
        """What the key had let through when a request was refused (``moment``, monotonic: when that request went out): in the
        minute before it, the sixth and the sixtieth of one, and since the clock's minute began (a limit counted by the
        clock's minutes shows there) — every client's on the key — and the other keys' minute beside it."""
        sent = [t for t in pacer.sent if t <= moment + 1e-6]
        into = (time.time() - (time.monotonic() - moment)) % 60.0
        count = lambda span: sum(1 for t in sent if t > moment - span)
        others = [(name, sum(1 for t in other.sent if moment - SPEED_TEST_WINDOW_S < t <= moment + 1e-6)) for name, other in self.speed_others(pacer)]
        return {"minute": count(SPEED_TEST_WINDOW_S), "sixth": count(SPEED_TEST_WINDOW_S / 6), "sixtieth": count(SPEED_TEST_WINDOW_S / 60),
                "clock": count(into), "into": into, "others": others}

    async def speed_step(self, pace: int, client: Any, signed: bool, path: str) -> dict:
        """One step: the key paced to ``pace`` for the test's step length, the readers filling what the mode's own requests leave,
        and over at the first 429 on the key — whoever met it (the pacer notes each: PredictPacer.limits). Over, too, at a 429
        on another of the bot's keys: Predict's limit may not be a key's alone (an address's, the account's), and the model
        trader's key and the rule taker's are not to be driven into theirs — the test ends there. The key's pace is the
        configured one again when this returns, however it ends.
        → {"pace", "verdict": held | short | refused | elsewhere | failed | stopped, "seconds", ...}"""
        import live
        key = self.speed_key()
        pacer = core.predict_pacer(key)
        run = {"on": True, "sent": 0, "fails": 0, "fail": "", "by": "", "went": 0.0, "noted": 0.0}
        hold = float(self.speed_state.get("step_s") or SPEED_TEST_STEP_S)
        real_send = client.send

        async def send(method: str, path_: str, payload: Any, timeout: int) -> Any:
            """The client's own send, and of the first read of the test's that was refused: when it went out, and which of the
            pacer's notes is its (the client's send has just made it)."""
            went = time.monotonic()
            try:
                return await real_send(method, path_, payload, timeout)
            except Exception as error:
                if live.http_status(error) == 429 and not run["went"]:
                    run["went"], run["noted"] = went, pacer.limits[-1][0] if pacer.limits else 0.0
                raise
        mark = pacer.limits[-1][0] if pacer.limits else float("-inf")
        last_429 = lambda other: other.limits[-1][0] if other.limits else float("-inf")
        elsewhere = lambda: next(((name, other) for name, other in self.speed_others(pacer) if last_429(other) > began), None)
        said_before = float((core.PREDICT_LIMITS_SAID.get(key) or {}).get("refused_at") or 0.0)
        out = {"pace": pace, "verdict": "", "seconds": 0.0, "mine": 0}
        began = time.monotonic()
        readers: list[asyncio.Task] = []
        try:
            client.send = send
            core.PREDICT_RATE_TEST[key] = float(pace)
            core.predict_pacer(key)  # (the pacer takes its pace when asked for: in force from here)
            readers = [asyncio.create_task(self.speed_reader(client, signed, path, run), name=f"preopen-speed-{i}") for i in range(SPEED_TEST_WORKERS)]
            while run["on"] and time.monotonic() - began < hold and not self.stopped():
                self.speed_state["note"] = (f"第 {len(self.speed_state.get('steps', ())) + 1} 档，每分钟 {pace} 次：已保持 {time.monotonic() - began:.0f} / "
                                            f"{hold:.0f} 秒，没被拒绝")
                await asyncio.sleep(SPEED_TEST_TICK_S)
                if (pacer.limits and pacer.limits[-1][0] > mark) or elsewhere() is not None:
                    break
        finally:
            run["on"] = False
            core.PREDICT_RATE_TEST.pop(key, None)
            core.predict_pacer(key)
            for task in readers:
                task.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
            client.__dict__.pop("send", None)
        ended = time.monotonic()
        out.update(seconds=ended - began, mine=run["sent"])
        first = next((at for at, _ in pacer.limits if at > mark), None)
        if first is not None:
            mine = bool(run["went"]) and run["noted"] == first  # the key's first 429 of the step was a read of the test's — else a request of the mode's own
            moment = run["went"] if mine else first
            said = core.PREDICT_LIMITS_SAID.get(key) or {}
            out.update(verdict="refused", seconds=moment - began, by="测速的读请求" if mine else "预挂自己的请求", **self.speed_counts(pacer, moment),
                       said=dict(said.get("refused") or {}) if float(said.get("refused_at") or 0.0) > said_before else None)
        elif (hit := elsewhere()) is not None:
            at = last_429(hit[1])
            out.update(verdict="elsewhere", seconds=at - began, where=hit[0], theirs=sum(1 for t in hit[1].sent if at - SPEED_TEST_WINDOW_S < t <= at + 1e-6),
                       minute=sum(1 for t in pacer.sent if at - SPEED_TEST_WINDOW_S < t <= at + 1e-6))
        elif run["fails"] >= SPEED_TEST_FAILS:
            out.update(verdict="failed", why=run["fail"])
        elif self.stopped():
            out.update(verdict="stopped")
        else:
            span = min(SPEED_TEST_WINDOW_S, ended - began)
            got = sum(1 for t in pacer.sent if t > ended - span)
            out.update(verdict="held" if got >= SPEED_TEST_REACHED * pace * span / 60.0 else "short", got=got, span=span,
                       rate=got * 60.0 / span if span > 0 else 0.0)
        return out

    async def speed_run(self, steps: list[int]) -> str:
        """/preopen 测速: the steps one after another, each in a stretch free of the mode's moments (speed_wait), to the first
        one that is not held — refused by Predict, the pace not reached, reads failing — or the top. The report (speed_report);
        the last test's is kept (SPEED_LAST) whether this returns or is cancelled (a stop, the mode restarting)."""
        state, key, why = self.speed_state, self.speed_key(), ""
        began = time.monotonic()
        try:
            client, target = self.speed_client(), self.speed_target()
            if target is None:
                why = "没有可以拿来读的东西了（挂着的单都撤了）"
            else:
                state["reads"] = "预挂自己的一张挂单" if target[0] else "一个市场的详情"
                for pace in steps:
                    state["next"] = pace
                    if time.monotonic() - began > SPEED_TEST_TOTAL_S:
                        why = f"已经测了 {SPEED_TEST_TOTAL_S / 60:.0f} 分钟，先停在这里"
                        break
                    if why := await self.speed_wait(float(state.get("step_s") or SPEED_TEST_STEP_S)):
                        break
                    step = await self.speed_step(pace, client, *target)
                    state["steps"].append(step)
                    if step["verdict"] != "held":
                        break
        except asyncio.CancelledError:
            why = state.get("ended") or "中止了（预挂模式重启，或部署）"
            raise
        except Exception as error:
            why = f"出错中止：{core.clean_error(error) or type(error).__name__}"
            LOG.warning("开盘前预挂测速：%s", why)
        finally:
            core.PREDICT_RATE_TEST.pop(key, None)
            core.predict_pacer(key)
            state.update(running=False, ended=why, took=time.monotonic() - began, note="")
            try:
                text, line = self.speed_report(state)
            except Exception as error:  # (the report is words about what is over: its failure ends nothing, and hides no cancellation)
                text = line = f"测速结束了，但报告没有写出来：{core.clean_error(error) or type(error).__name__}"
                LOG.warning("开盘前预挂测速：%s", text)
            SPEED_LAST.clear()
            SPEED_LAST.update(at=self.now(), text=text, line=line)
        return text

    def speed_report(self, state: dict) -> tuple[str, str]:
        """(the test's report, its conclusion in a line for the status): each step's outcome in order, then what it says of
        the limit — at most one less than the key's minute when Predict refused, at least what the last step held — and the
        pace that leaves a cancel's borrowing room under it (SPEED_TEST_MARGIN), against the pace in force."""
        key = self.speed_key()
        now_pace = core.predict_rate(key)
        steps, marks = state.get("steps") or [], "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"
        lines = [f"🧪 预挂专用 Key 测速（{day_hms(int(state.get('began_ms') or self.now()), self.now())} 开始，用时 {max(1, round(float(state.get('took') or 0) / 60))} 分钟；"
                 f"读的是{state.get('reads') or '——'}，排在预挂自己的请求后面）"]
        held = [s for s in steps if s["verdict"] == "held"]
        refused = next((s for s in steps if s["verdict"] == "refused"), None)
        for i, s in enumerate(steps):
            head = f"{marks[i] if i < len(marks) else str(i + 1) + '.'} 每分钟 {s['pace']} 次："
            if s["verdict"] == "held":
                lines.append(head + f"保持了 {s['seconds']:.0f} 秒，没被拒绝（最后 {s['span']:.0f} 秒这把 Key 实发 {s['got']} 次，合每分钟 {s['rate']:.0f} 次）")
            elif s["verdict"] == "short":
                lines.append(head + f"没被拒绝，但没发到这个速度——最后 {s['span']:.0f} 秒这把 Key 只发了 {s['got']} 次（合每分钟 {s['rate']:.0f} 次）：请求往返太慢，再往上这次测不出来")
            elif s["verdict"] == "refused":
                others = "；同一分钟" + "、".join(f"{name} {n} 次" for name, n in s["others"]) if s.get("others") else ""
                said = ("；Predict 这次拒绝的应答" + ("带的是：" + "、".join(f"{k} {v}" for k, v in s["said"].items()) if s["said"] else "没有带限额信息")
                        if s.get("said") is not None else "")
                lines.append(head + f"第 {max(0.0, s['seconds']):.0f} 秒被拒绝（429），被拒的是{s['by']}——那一刻这把 Key 最近 {SPEED_TEST_WINDOW_S:.0f} 秒发了 {s['minute']} 次"
                             f"（含被拒的这一次），最近 {SPEED_TEST_WINDOW_S / 6:.0f} 秒 {s['sixth']} 次、最近 {SPEED_TEST_WINDOW_S / 60:.0f} 秒 {s['sixtieth']} 次；"
                             f"按钟表上的整分钟算，这一分钟（已过 {s['into']:.0f} 秒）发了 {s['clock']} 次" + others + said)
            elif s["verdict"] == "elsewhere":
                lines.append(head + f"第 {max(0.0, s['seconds']):.0f} 秒，{s['where']}（不是在测的这一把）被 Predict 拒绝了一次（429），测速马上停了——那一刻在测的这把 Key 最近 "
                             f"{SPEED_TEST_WINDOW_S:.0f} 秒发了 {s['minute']} 次、没被拒绝，{s['where']}自己最近 {SPEED_TEST_WINDOW_S:.0f} 秒发了 {s['theirs']} 次。"
                             f"可能是巧合（{s['where']}自己发到了上限），也可能 Predict 的限额不只按 Key 算（比如还按 IP 或按账户）：先别再往上测，发 /diag 看各把 Key 的 429")
            elif s["verdict"] == "failed":
                lines.append(head + f"读请求连续失败（不是被拒绝）：{s.get('why') or '原因不明'}——没测成")
            else:
                lines.append(head + "中途停了")
        if state.get("ended"):
            lines.append("中途结束：" + str(state["ended"]))
        best = max((s["rate"] for s in held), default=0.0)
        if refused is not None:
            scale = 60.0 / SPEED_TEST_WINDOW_S  # (a count over the window as a minute's: the same figure, the window being the minute)
            top = max(1, round((int(refused["minute"]) - 1) * scale))
            # Predict may count the last sixty seconds, or the clock's minutes — the refused request then was one past the limit
            # in the minute under way, which is fewer than in the last sixty seconds. That reading stands only where it does
            # not contradict what was held (a step held two minutes had one whole clock minute at its pace; with none held,
            # the pace the key has long run at): then the limit lies between the two, and the lower one is what to go by
            floor = best if held else now_pace
            clock = int(refused.get("clock") or 0) - 1
            limit = clock if SPEED_TEST_WINDOW_S == 60.0 and floor * 0.98 <= clock < top else top
            advised = (limit - SPEED_TEST_MARGIN) // 5 * 5
            odd = bool(held) and refused["minute"] * scale < best * 0.9
            line = ((f"这把 Key 一分钟最多约 {limit} 次" if limit == top else
                     f"这把 Key 一分钟最多 {limit}～{top} 次（Predict 要是按钟表上的整分钟计数，就是 {limit}：被拒的是那一分钟里的第 {clock + 1} 次；按 {limit} 算）")
                    + (f"（每分钟 {held[-1]['pace']} 次那一档整整保持住了）" if held else "（第一档就被拒绝了）"))
            lines.append("结论：" + line + "。"
                         + ("但被拒绝时一分钟里的请求数比上一档保持住的还少：Predict 的限额可能不只按每分钟算（比如还按更短的时间），或者这把 Key 还有别处在用——这个数只能当参考。" if odd else ""))
            if advised > now_pace + 1e-9:
                lines.append(f"建议：把控制台“预挂专用 Key：每分钟请求数”设成 {advised}（比上限低 {SPEED_TEST_MARGIN}：撤单可以预支名额，一分钟里最多会多出 16 次）。"
                             f"现在是 {now_pace:g}，能快约 {(advised / now_pace - 1) * 100:.0f}%。" if now_pace > 0 else
                             f"建议：把控制台“预挂专用 Key：每分钟请求数”设成 {advised}（比上限低 {SPEED_TEST_MARGIN}）。")
            else:
                lines.append(f"建议：不用改。现在的节拍每分钟 {now_pace:g} 次已经是贴着上限的安全值（撤单可以预支名额，一分钟里最多会多出 16 次，所以要比上限低 {SPEED_TEST_MARGIN} 左右）"
                             "——单靠这一把 Key 没有再提速的余地，要更快只能再加一把预挂用的 Key，或者减少每场要发的请求。")
        elif held:
            top = held[-1]["pace"]
            line = f"到每分钟 {top} 次都没被拒绝，上限不低于 {best:.0f}"
            more = next((p for p in SPEED_TEST_STEPS if p > top), 0)
            lines.append("结论：" + line + f"（每档保持 {float(state.get('step_s') or SPEED_TEST_STEP_S):.0f} 秒）。"
                         + (f"想知道到底多高，发 /preopen 测速 {min(SPEED_TEST_STEPS[-1], max(more, top * 3 // 2 // 50 * 50))}。" if more and steps[-1]["verdict"] == "held" and not state.get("ended") else "")
                         + (f"想先用上，把控制台“预挂专用 Key：每分钟请求数”设成 {int(top) - SPEED_TEST_MARGIN}。"
                            if top - SPEED_TEST_MARGIN > now_pace and steps[-1]["verdict"] != "elsewhere" else ""))
        else:
            line = "没有测出结果" + (f"（{state['ended']}）" if state.get("ended") else "")
            lines.append("结论：" + line + "。")
        lines.append(f"测速已结束，这把 Key 的节拍是每分钟 {now_pace:g} 次（和测之前一样）。说明：量的是读请求；下单请求如果另有单独的限额，这个测不出来。")
        return "\n".join(lines), line

    def speed_progress(self) -> str:
        """What the test under way has done and does now, in a line (the status, and the command asked again meanwhile)."""
        state = self.speed_state
        done = "、".join(f"{s['pace']} {'通过' if s['verdict'] == 'held' else '被拒绝' if s['verdict'] == 'refused' else '别的 Key 被拒绝' if s['verdict'] == 'elsewhere' else '没测成'}"
                        for s in state.get("steps") or ())
        return (f"{day_hms(int(state.get('began_ms') or self.now()), self.now())} 开始，要测每分钟 " + "、".join(str(p) for p in state.get("paces") or ()) + " 次这几档"
                + (f"；已完成：{done}" if done else "") + (f"；现在：{state['note']}" if state.get("note") else ""))

    def speed_start(self, top: int = 0) -> tuple[Any, str]:
        """/preopen 测速 [top]: (the test's task, what to say now); (None, why) when none starts — one is under way, or
        speed_refusal."""
        if self.speed_task is not None and not self.speed_task.done():
            return None, "测速已经在跑（/preopen 测速 停 可以中止）：" + self.speed_progress()
        if why := self.speed_refusal():
            return None, "❌ 现在不能测速：" + why
        # how long a step lasts: SPEED_TEST_STEP_S, or what the mode's moments leave room for where that is less (no shorter than the least)
        room = self.speed_room(self.now())
        hold = SPEED_TEST_STEP_S if room >= SPEED_TEST_STEP_S else float(int(room // 5) * 5)
        if hold < min(SPEED_TEST_STEP_MIN_S, SPEED_TEST_STEP_S):
            return None, (f"❌ 现在不能测速：撤单 / 新场次发布的时刻排得太密——接下来 {SPEED_TEST_WAIT_S / 60:.0f} 分钟里最长的空档只够一档跑 {max(0.0, room):.0f} 秒，"
                          f"至少要 {SPEED_TEST_STEP_MIN_S:.0f} 秒（每档前后还要各留 {SPEED_TEST_AFTER_S:.0f} 和 {SPEED_TEST_CLEAR_S:.0f} 秒）")
        top = min(SPEED_TEST_STEPS[-1], max(SPEED_TEST_STEPS[0], int(top or SPEED_TEST_TOP)))
        steps = [pace for pace in SPEED_TEST_STEPS if pace <= top]
        self.speed_state = {"running": True, "began_ms": self.now(), "paces": steps, "steps": [], "note": "", "ended": "", "next": steps[0], "step_s": hold}
        self.speed_task = asyncio.create_task(self.speed_run(steps), name="preopen-speed")
        return self.speed_task, (
            f"🧪 开始测速：把预挂专用 Key 的请求一档一档往上顶——每分钟 {'、'.join(str(p) for p in steps)} 次，每档保持 {hold:.0f} 秒"
            + (f"（空档不够 {SPEED_TEST_STEP_S:.0f} 秒，这次缩短了）" if hold < SPEED_TEST_STEP_S else "") + "，"
            "到 Predict 第一次拒绝（429）或到顶为止。\n"
            "· 用的是只读请求（反复读预挂自己的一张挂单），排在预挂自己的请求后面，挂单、撤单照常。\n"
            "· 每一档只在“撤单 / 新场次发布 / 规则吃单抢单”之间的空档里跑，所以有 5 分钟卡时大约每 5 分钟才跑一档；等不到空档会说明原因后停下。\n"
            "· 被拒绝的那一下，这把 Key 上预挂自己的请求也可能被拒绝一次、停约 20 秒——已经避开撤单和发布的时刻。\n"
            "· 测的过程中如果别的 Key（主 Key、盘口、规则吃单）被 Predict 拒绝，测速马上停并说明：那说明限额可能不只按 Key 算。\n"
            f"· 测完节拍自动回到现在的每分钟 {core.predict_rate(self.speed_key()):g} 次，结果发给你；/preopen 能看进度，/preopen 测速 停 可以中止。")

    def speed_stop(self) -> str:
        """/preopen 测速 停: the test under way ended, the key's pace as configured at once."""
        task = self.speed_task
        if task is None or task.done():
            return "现在没有在跑的测速。" + (f"上次（{day_hms(int(SPEED_LAST['at']), self.now())}）：{SPEED_LAST['line']}" if SPEED_LAST.get("line") else "")
        self.speed_state["ended"] = "手动停止"
        core.PREDICT_RATE_TEST.pop(self.speed_key(), None)
        core.predict_pacer(self.speed_key())
        task.cancel()
        return f"测速已中止，这把 Key 的节拍回到每分钟 {core.predict_rate(self.speed_key()):g} 次。"

    def speed_test_line(self) -> str:
        """The status's line on the speed test: the one under way, else the last one's conclusion."""
        if self.speed_task is not None and not self.speed_task.done():
            return "\n测速：进行中——" + self.speed_progress() + "（/preopen 测速 停 可以中止）"
        return f"\n上次测速（{when(int(SPEED_LAST['at']), self.now())}）：{SPEED_LAST['line']}（重新测：/preopen 测速）" if SPEED_LAST.get("line") else ""

    def borrow_line(self) -> str:
        """What /preopen says of the rule taker's key (1.154.21): borrowed now and how much went out on it, or why not."""
        if self.lent_api is None:
            return ""
        why = self.borrow_why()
        return ("规则吃单的 Key 空闲时借来用（RULE_KEY_LEND）：" + (f"现在不借——{why}" if why else "现在在借")
                + f"，最近一分钟走了 {self.lent_last()} 次；")

    def sprint_lead_ms(self) -> int:
        """How long after a window's entry into the range the fast probing starts: SPRINT_EARLY_MS before the soonest of the recent
        listing delays (listing_lags, MIN_LAGS at least); 0 — from the entry, as before — until there are that many."""
        if len(self.listing_lags) < MIN_LAGS:
            return 0
        return max(0, min(self.listing_lags) - SPRINT_EARLY_MS)

    async def discovery_loop(self) -> None:
        """The discovery on its own (1.131.0: the refreshes have their own loop — a batch of reads never delays a listing's find)."""
        while not self.stopped():
            try:
                if not self.blocked():  # the listings every tick; the known windows' re-read once a poll (and never while a listing is expected: discover)
                    await self.discover(probe_only=self.now() - self.rescan_ms < self.settings.poll * 1000)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.error = core.clean_error(error) or type(error).__name__
                LOG.warning("开盘前市场扫描：%s", self.error)
            await asyncio.sleep(self.poll_wait())

    async def refresh_loop(self) -> None:
        while not self.stopped():
            try:
                if not self.blocked() and not self.first_snapshot_pending():  # 1.154.8: the first snapshot's pages first
                    await self.refresh_active()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.error = core.clean_error(error) or type(error).__name__
                LOG.warning("开盘前市场重读：%s", self.error)
            await asyncio.sleep(self.settings.poll)

    async def cancellation_loop(self) -> None:
        """The withdrawals at their time, the retries, the housekeeping: a turn every half second (cancellation_turns). The loop's own
        withdrawals still under way (asides, 1.155.44) end with it, as the one it waited for did."""
        try:
            await self.cancellation_turns()
        finally:
            asides, self.asides = list(self.asides), {}
            for task in asides:
                task.cancel()
            await asyncio.gather(*asides, return_exceptions=True)

    async def cancellation_turns(self) -> None:
        while not self.stopped():
            self.unpark()
            now = self.now()
            def count(client: Any) -> int:  # a fake's calls are a list
                made = getattr(client, "calls", 0)
                return len(made) if isinstance(made, list) else int(made or 0)
            calls = sum(count(client) for client in {id(x): x for x in (self.api, self.cancel_api, self.bulk_client(), self.snapshot_client(), self.first(),
                                                                        self.watch_client(),  # (1.155.60: the watch's polls are the key's requests too)
                                                                        self.lent_api, self.lent_snap_api, *self.more, *self.more_cancel.values()) if x is not None}.values())
            self.lent_keep_warm()
            self.first_keep_warm()
            self.own_keep_warm()
            self.more_keep_warm()
            if not self.rate_samples or now - self.rate_samples[-1][0] >= 500:
                self.rate_samples.append((now, calls))
            self.note_speed(now)
            self.fast_watch()
            await self.check_cards(now)
            self.note_cooldown()
            yielding = self.yielding() > 0  # 1.154.23: the housekeeping after the rule taker's seconds (the cancels at their time go on)
            if now - self.stuck_checked_ms >= 60_000 and not yielding:
                self.stuck_checked_ms = now
                self.say_one(self.check_stuck, now)
            if not self.say_one(self.tell_taken_off, now):
                self.taken_off["since_ms"] = 0  # (told with the next ones found: not tried at every turn)
            self.check_loss_stop(now)  # 1.155.12: this mode's own loss line kept / lifted (withdrawing judges by it: due withdraws below)
            self.check_card_stops(now)  # 1.155.24: ...and each card's own (card_stopped: due withdraws that card's windows of the day below)
            try:
                self.check_watch(now)  # 1.155.60: ...and a watched address's stop: BTC 5-minute's rounds near their start, beside the loop
            except Exception as error:  # (a fault of it stops no withdrawal at its time)
                self.error = f"指定地址出现就停：{core.clean_error(error) or type(error).__name__}"
            due = self.due(now)

            def also(pairs: list[dict]) -> list[dict]:
                # (one whose reconcile runs already too: in its last stretch the loop asks for the removal again itself, below — a
                # reconcile asks for one order after the other, and the second stands until the first is answered)
                have = {p["slug"] for p in due}
                return [p for p in pairs if p["slug"] not in have]
            # 1.155.44: the loop's withdrawals that have ended since the last turn, a card's hold's just now included (asides_done): what
            # they left is this turn's to take on
            ended, left = self.asides_done()  # (left, 1.155.14: the ids a withdrawal could not send — a rate limit)
            due += also(ended)
            if due:
                active = [p for p in due if p["phase"] == "active"]
                if active:
                    # 1.155.14 (an outside audit, 12-07: A2): one try each (patient=False), however many are due. More than BULK_MIN_IDS
                    # went patient here, awaited by this loop: a cooldown waited out, a failed batch tried again and split, with no
                    # deadline — and meanwhile no window in its last stretch was retried (sprint), no other cancel time looked at.
                    # What one try leaves, the loop takes on as it always took on a closing pair's, from this turn on: a window in
                    # its last stretch every SPRINT_MS (sprint, below), the rest in batches beside this loop (bulk_task) or each
                    # by its own reconcile (remove_pairs, book_due)
                    # 1.155.44: ...and it no longer waits for Predict's answers past its own sleep (answers). A stopped card's portion is
                    # a withdrawal of its own, behind the windows at their cancel time (theirs ends with their own answers)
                    jobs = []
                    for part in ([p for p in active if p["slug"] not in self.portion], [p for p in active if p["slug"] in self.portion]):
                        if part:
                            if part[0]["slug"] in self.portion:
                                self.note_halved(part)  # 1.155.54 (a stopped card's are not)
                            jobs.append(self.beside(self.cancel_many(part, "到时撤单或真实交易暂停", free=True, patient=False), part))
                            if part[0]["slug"] in self.portion:
                                self.portion_task = jobs[-1]
                    await self.answers(*jobs)
                    ended, unsent = self.asides_done()
                    left |= unsent
                    due += also(ended)  # (theirs are in due already — but for a pair still being placed as the turn began: see due)
                # 1.141.1: a window in its last stretch (past its cancel time, before its signed expiry) with an order still out is
                # removed from here, one try every SPRINT_MS — never queued behind the final reads a big withdrawal left
                # (1.155.18, the sixth outside audit, P2-05: a batch's hold included — a window past its cancel time in a batch that waits out
                # its key's cooldown, or sends its turn last, stood on the book into its start meanwhile; a removal sent twice is a noop)
                # (1.155.44: one asked for a moment ago and not answered yet waits its SPRINT_MS: asked_lately)
                sprint = [p for p in due if p["phase"] != "active" and self.in_sprint(p) and removable_ids(p) and not self.asked_lately(p)]
                if sprint:
                    await self.answers(self.beside(self.remove_pairs(sprint, patient=False), []))
                done = {p["slug"] for p in sprint}
                stale = [p for p in due if p["phase"] != "active" and p["slug"] not in done and p["slug"] not in self.cancelling and p["slug"] not in self.bulk_slugs]
                heavy = [p for p in stale if removable_ids(p) and int(p.get("bulk_refused") or 0) < BULK_REFUSED_MAX]
                # 1.155.14 (an independent re-check of A2): what a rate limit left of this turn's own withdrawal goes in batches at
                # once, however few — a pause's far windows waited their retry (15, 30, 60 s on), a reconcile each failing in
                # the cooldown meanwhile, where the patient withdrawal before A2 waited the cooldown out and sent them
                pressed = bool(left) and any(oid in left for p in heavy for oid in removable_ids(p))
                if pressed or sum(len(removable_ids(p)) for p in heavy) > BULK_MIN_IDS:
                    # 1.141.0: many closing pairs with orders out (a settings change withdrew them, a batch left them): in batches,
                    # beside this loop — the windows at their cancel time go on being withdrawn on time meanwhile
                    if self.bulk_task is None or self.bulk_task.done():
                        self.bulk_task = asyncio.create_task(self.remove_pairs(heavy, patient=True), name="preopen-bulk")
                    held = {p["slug"] for p in heavy}  # the running batch's turn ends first: these wait for the next
                    stale = [p for p in stale if p["slug"] not in held]
                self.book_due(stale)
            try:
                self.check_surge(self.now())  # 1.155.53: BTC 5-minute's next round, the side BTC has just run to (after this turn's due cancels, as all that follows)
            except Exception as error:  # (a fault of it stops no withdrawal at its time)
                self.error = f"急涨急跌撤一边：{core.clean_error(error) or type(error).__name__}"
            self.write_again(now)  # 1.155.43: a ledger that could not be written, tried again
            # 1.155.10 (outside audits, 12-04: A §4 (c)): the hour's move into the archive (tens of milliseconds, a disk wait each
            # chunk) — and the archive's oldest deleted (purge) — after this turn's due cancels are out, not ahead of them
            if now - self.archived_ms >= ARCHIVE_EVERY_MS and not yielding:
                self.archive(now)  # (never raises; only accounted, closed records go: none this loop or a task of it still works on)
            if now - self.purged_ms >= PURGE_EVERY_MS and not yielding:
                self.purge(now)  # (never raises; PURGE_BUDGET_S at most)
            if self.winding and self.rest_cleared(now):
                waiting = self.results_awaited(now)
                if not self.wound_told:  # (said when the orders are off the book, as before — not hours later, when the last result is in)
                    self.wound_told = True
                    unread = [record_key(p) for p in self.ledger.rows.values() if not p.get("accounted") and any(not order_verified(o) for o in p["orders"].values())]
                    self.notify(f"✅ 开盘前预挂已关闭：本模式的挂单已全部撤完" + (f"（{rounds_text(unread)}的成交还没核对完，下次开启时接着核对）" if unread else "")
                                + (f"；还有 {waiting} 场有成交、等结果：出结果后照常结算入账，都结算完本模式才停" if waiting else "")
                                + (f"；{owed}还没写进数据库，写进去后本模式才停" if (owed := self.ledger.owed_text()) else ""), key="preopen:wound")
                if not waiting and not self.ledger.owes:  # 1.155.46 (P1-001): what the file has not taken is in this memory alone
                    LOG.info("开盘前预挂收尾完成：%s", self.winding)
                    self.stop.set()
                    return
            # 1.154.20: the records not accounted (Ledger.pending), and a look's task only for a pair it would read an order of.
            # 11-17: 12,143 resting pairs, every one covered by the account snapshot — and every five seconds a task was made for
            # each (a coroutine, the gate, monitor_pair finding nothing to read), 12,000 at once: the event loop held some 200 ms
            # each time, and at every pass until the first snapshot after a start. What such a task did is done here: the look
            # is noted (checked_ms), nothing else
            clock = self.now()
            covered = bool(self.account_at) and clock - self.account_at <= self.account_stale_ms()
            for pair in self.ledger.pending():
                if pair["phase"] == "active" and now - int(pair.get("checked_ms") or 0) >= MONITOR_MS and now - int(pair.get("created_ms") or 0) >= 10_000:
                    key = "monitor:" + pair["slug"]  # (a look due: not a task for every active pair twice a second)
                    if not self.account_at:
                        pass  # no snapshot yet: monitor_pair looks at nothing (the first one covers every resting order at once)
                    elif not self.monitor_reads(pair, clock, covered):
                        pair["checked_ms"] = clock  # every order of it covered by the snapshot, or not open: the look, as monitor_pair notes it
                    elif key not in self.settling or self.settling[key].done():
                        async def monitor(p: dict = pair) -> None:
                            async with self.settle_gate:
                                try:
                                    await self.monitor_pair(p)
                                except asyncio.CancelledError:
                                    raise
                                except Exception as error:
                                    self.error = core.clean_error(error)
                        self.settling[key] = asyncio.create_task(monitor(), name=key)
                if pair.get("accounted") or clock < settle_from(pair):
                    continue
                key = "settle:" + pair["slug"]
                if key in self.settling and not self.settling[key].done():
                    continue
                async def settle(p: dict = pair) -> None:
                    async with self.settle_gate:
                        try:
                            await self.settle_pair(p)
                        except asyncio.CancelledError:
                            raise
                        except Exception as error:
                            self.error = core.clean_error(error)
                self.settling[key] = asyncio.create_task(settle(), name=key)
            self.settling = {k: t for k, t in self.settling.items() if not t.done()}
            await self.cancel_rest()

    async def run(self) -> None:
        jobs: list[asyncio.Task] = []
        stops: list[asyncio.Task] = []
        try:
            try:
                # Audit PRE-CRASH-WITHDRAW: adopt() inside the guard whose finally runs on_stop. It ran before it, so a failure
                # there (a record it must change — a window that started during a restart, a pair to withdraw — on a ledger
                # it cannot write) ended the mode with the orders it had just taken over left resting, unmonitored, while
                # the crash notice said they were withdrawn; now it withdraws them like any crash.
                with contextlib.closing(self.adopting()) as steps:  # the last run's pairs: taken over as they are, or withdrawn and reconciled
                    for _ in steps:
                        await asyncio.sleep(0)  # (1.155.55: the event loop's turn between two)
                self.workers_started = self.place_workers()
                jobs = [asyncio.create_task(self.account_loop(), name="preopen-account"),
                        asyncio.create_task(self.discovery_loop(), name="preopen-discovery"),
                        asyncio.create_task(self.refresh_loop(), name="preopen-refresh"),
                        asyncio.create_task(self.cancellation_loop(), name="preopen-cancel"),
                        asyncio.create_task(self.sniff_loop(), name="preopen-sniff"),  # 1.154.93
                        asyncio.create_task(self.watch_loop(), name="preopen-watch"),  # 1.155.60
                        *(asyncio.create_task(self.placement_worker(), name=f"preopen-place-{i}") for i in range(self.workers_started)),
                        *([asyncio.create_task(self.reconcile_loop(), name="preopen-reconcile")] if self.reconciling() else [])]  # 1.155.21
                if self.auto_pending():  # 1.154.64: Predict's limits from the first answers (the snapshot's first page, a probe)
                    self.auto_task = asyncio.create_task(self.auto_limits(), name="preopen-auto-limits")
                stops = [asyncio.create_task(self.owner.stopping.wait()), asyncio.create_task(self.stop.wait())]
                await asyncio.wait([*stops, *jobs], return_when=asyncio.FIRST_COMPLETED)
                for job in jobs:
                    if job.done() and not job.cancelled() and job.exception():
                        raise job.exception()
            finally:
                bulk = [task for task in (self.bulk_task, self.lent_warm, self.first_warm, self.own_warm, self.apart_task, *self.reads_apart.values(), self.speed_task, self.auto_task, *self.extra_workers,
                                          *self.queue_looks.values(), *self.open_looks.values(), *self.sniff_tasks, self.more_warm,
                                          *self.allowance_tasks)
                        if task is not None]  # (1.155.18, the sixth outside audit, P2-12: the further keys' sign-ins too — more_warm ran on past the pools)  # (first_warm: 1.154.33; the speed test: 1.154.58; the limits' wait and the workers it started: 1.154.64; the book reads: 1.154.90)
                for job in [*stops, *jobs, *bulk]:
                    job.cancel()
                await asyncio.gather(*stops, *jobs, *bulk, return_exceptions=True)
                await self.on_stop()
                for task in self.settling.values():
                    task.cancel()
                await asyncio.gather(*self.settling.values(), return_exceptions=True)
                if self.ledger.owes and not self.keep(force=True):  # 1.155.43: the last try before the ledger is closed
                    LOG.error("开盘前预挂停止：%s没写进数据库（%s）；预挂再启动时接着补记，整个机器人重启的话按 Predict 核对",
                              self.ledger.owed_text(), self.unwritten_why)  # (1.155.46: LiveBot.preopen_unsaved)
        finally:
            self.alive = False  # the model trader opens orders again (LiveBot.preopen_active)

    def timing_line(self) -> str:
        """What the last windows measured: the cancel's round trip and how long before the start it was confirmed, and how
        long before the start the listing first showed them OPEN — the evidence PREOPEN_CANCEL_SECONDS is set against."""
        rows = sorted(self.ledger.rows.values(), key=operator.itemgetter("cancel_ms"))
        # the scheduled cancels only: a withdrawal at a restart or a settings change says nothing about the last stretch
        sent, sent_n = self.ledger.last_rounds(rows, 20, lambda p: p.get("cancel_sent_ms") and p.get("cancel_done_ms") and p["cancel_sent_ms"] >= p["cancel_ms"] - 1000)
        parts = []
        if sent:
            trips = sorted((p["cancel_done_ms"] - p["cancel_sent_ms"]) / 1000 for p in sent)
            leads = sorted((p["start_ms"] - p["cancel_done_ms"]) / 1000 for p in sent)
            parts.append(f"撤单确认用时中位 {trips[len(trips) // 2]:.1f} 秒（最长 {trips[-1]:.1f}），确认时距开场中位 {leads[len(leads) // 2]:.0f} 秒"
                         f"（最短 {leads[0]:.0f}；最近 {sent_n} 场）")
        else:
            parts.append("撤单确认用时：还没有撤过")
        opened, opened_n = self.ledger.last_rounds(rows, 20, lambda p: p.get("open_seen_ms"))
        if opened:
            leads = sorted((p["start_ms"] - p["open_seen_ms"]) / 1000 for p in opened)
            parts.append(f"撮合开启（列表显示 OPEN）在开场前中位 {leads[len(leads) // 2]:.0f} 秒（最早 {leads[-1]:.0f}、最晚 {leads[0]:.0f}；{opened_n} 场）")
        else:
            unseen = len({window_of(p) for p in rows if not p.get("open_seen_ms") and self.now() >= p["cancel_ms"]})
            parts.append(f"撮合开启：{unseen} 场到撤单时还没见到 OPEN" if unseen else "撮合开启：还没有观察")
        placed, placed_n = self.ledger.last_rounds(rows, 20, lambda p: p.get("created_ms"))
        if placed:  # how long before the start a window was found listed and placed: the evidence PREOPEN_AHEAD_MINUTES is set against
            leads = sorted((p["start_ms"] - p["created_ms"]) / 60_000 for p in placed)
            parts.append(f"挂上时距开场中位 {leads[len(leads) // 2]:.0f} 分钟（最长 {leads[-1]:.0f}；{placed_n} 场）"
                         + ("，贴着提前范围：Predict 可能发布得更早，可调大 PREOPEN_AHEAD_MINUTES"
                            if self.settings.ahead_minutes < 1440 and leads[-1] >= self.settings.ahead_minutes - 15 else ""))
        # (1.154.94: the first levels — a listing's deeper ones wait FRESH_DEEP_WAIT_MS on purpose: not the queue position's)
        quick = list(itertools.islice((p for p in reversed(rows) if p.get("seen_ms") and p.get("placed_ms") and p.get("created_ms") and not int(p.get("level") or 0)), 20))
        # 1.154.63: a listing found while this start's first account snapshot was still being read waited for it (hold) — 11-26
        # 16:25:54, the settings saved twice and the bot deployed within minutes, each a start and a first read of 188 pages
        # (52 s): 发现→挂上 read 27.1 s for the listing that fell in one, the first after 2.5 s ones. Said apart, not in the median
        first_done = int(getattr(self, "first_snapshot_ms", 0) or 0)
        waited = [p for p in quick if first_done and int(self.started_ms) <= int(p["seen_ms"]) < first_done]
        normal = [p for p in quick if not any(p is w for w in waited)]
        if normal:  # from the discovery's read of the listing to both orders answered: the bot's own share of the queue position (1.133.0)
            spans = sorted((int(p["placed_ms"]) - int(p["seen_ms"])) / 1000 for p in normal)
            parts.append(f"发现→挂上中位 {spans[len(spans) // 2]:.1f} 秒（最长 {spans[-1]:.1f}；{len(normal)} 场）")
        if waited:
            spans = sorted((int(p["placed_ms"]) - int(p["seen_ms"])) / 1000 for p in waited)
            parts.append(f"另有 {len(waited)} 场是本次启动后等第一次账户快照读完才挂上的（发现→挂上 {spans[0]:.0f}～{spans[-1]:.0f} 秒；"
                         f"启动后 {(first_done - int(self.started_ms)) / 1000:.0f} 秒读完——改设置、重新部署都会重新启动）")
        if self.listing_deltas:  # each new listing against the moment expected (the last one a cycle on): how well the fast poll is aimed
            deltas = sorted(d / 1000 for d in self.listing_deltas)
            parts.append(f"发布比预计中位 {deltas[len(deltas) // 2]:+.0f} 秒（最早 {deltas[0]:+.0f}、最晚 {deltas[-1]:+.0f}；{len(deltas)} 次）")
        if self.listing_lags:  # 1.154.0: how long after entering the range a window is listed; the fast probing starts just before the soonest
            lags = sorted(d / 1000 for d in self.listing_lags)
            parts.append(f"进入范围到发布中位 {lags[len(lags) // 2]:.0f} 秒（最早 {lags[0]:.0f}；{len(lags)} 次），"
                         + (f"进入范围 {self.sprint_lead_ms() / 1000:.0f} 秒后开始每 {FAST_POLL_S:g} 秒探测" if self.sprint_lead_ms() else "进入范围就开始快速探测（样本还不够）"))
        if brief := self.queue_brief():  # 1.154.90
            parts.append(brief)
        return "；".join(parts)

    def finals_line(self) -> str:
        """The status's line on the withdrawn pairs whose orders' final fills are still to read (1.154.54): how many, how many
        were released in the last minute, and how long the rest takes at that pace — a changed setting or a stop withdraws
        thousands at once, each order read once LATE_FILL_MS after it left the book, at the key's pace. 11-26: "it has been
        twenty minutes and nothing is placed again" — and nothing in /preopen said why, or for how long. "" with few waiting."""
        waiting = sum(1 for p in self.ledger.pending()
                      if not p.get("accounted") and p["phase"] != "active" and any(o["state"] == "removed" for o in p["orders"].values()))
        if waiting < FINALS_SAID:
            return ""
        last = sum(1 for at in self.released_at if at >= self.now() - 60_000)
        pace = f"最近一分钟核对完 {last} 条，照这个速度还要约 {max(1, round(waiting / last))} 分钟" if last else "最近一分钟还没有核对完的"
        return (f"\n撤后待核对：{waiting} 条（撤掉的单要在撤后 {LATE_FILL_MS // 1000} 秒逐张读一次成交，确认没成交才释放、才能重新挂；"
                f"离开场近的先读，读完一场重挂一场，新发布的场次不受影响；{pace}）")

    def unquotable(self) -> tuple[list[dict], list[dict], list[dict]]:
        """The coming windows' levels (start beyond the new-order cutoff) this mode does not quote now, the soonest first: (their
        failures at MAX_ATTEMPTS, refused by Predict for good, refused and to be quoted again) — each level's latest record
        (1.131.6: /preopen says so; a window that went missing used to say nothing). 1.154.65: a refused level is quoted again
        REFUSED_RETRY_MS after the refusal while its window starts REFUSED_RETRY_AHEAD_MS or more on and its failures are
        under the cap (refused_retry_due); the rest are refused for good."""
        strikes = self.ledger.strikes()
        now = self.now()
        # 1.154.20: a window that has begun is listed by nothing below (its start is under every cutoff): its level's records — one start a
        # level — need no look. 1.155.55: nor does a level with no record accounted and off the book: its latest rests, or is not read to its end
        over = {record_key(p) for p in self.ledger.rows.values() if p.get("accounted") and p["phase"] != "active" and int(p.get("start_ms") or 0) > now}
        latest = sorted(((k, *self.ledger.latest(k)) for k in over), key=operator.itemgetter(2))  # (in the order the records are kept in)
        spent, refused, again = [], [], []
        for k, p, _ in latest:
            cutoff = self.now() + self.settings.timing(str(p.get("key") or "")).entry_cutoff * 1000  # (1.152.0: BTC 5-minute's own)
            if p["phase"] == "active" or not p.get("accounted") or int(p.get("start_ms") or 0) <= cutoff:
                continue
            if refused_pair(p):
                later = strikes.get(k, 0) < MAX_ATTEMPTS and int(p["start_ms"]) - self.now() >= REFUSED_RETRY_AHEAD_MS
                (again if later else refused).append(p)
            elif strikes.get(k, 0) >= MAX_ATTEMPTS:
                spent.append(p)
        soonest = lambda ps: sorted(ps, key=lambda p: int(p.get("start_ms") or 0))
        return soonest(spent), soonest(refused), soonest(again)

    def unplaced(self, starts: list | None = None) -> tuple[int, int, float]:
        """The listed windows' levels not quoted now — (windows, level-pairs, the reservation they would take): what the cap
        keeps back, so the status can say what PREOPEN_MAX_OPEN_USD would need to be for all of them (1.132.1). A card's
        windows up to the latest one seen listed count as listed; a level with its failures at the cap does not count, nor (1.155.48) one
        withdrawn with a fill: its position is that level's, it is not quoted again (supersedable) — after PREOPEN_OFF_HOURS was set and lifted
        it was counted as 补挂中 to its window's start. ``starts``: window_starts as the caller has just read it (the status)."""
        now = self.now()
        # (1.155.55: one that rests is never accounted — bookkeep, settle_pair; 1.155.56: by its own name — one that stepped aside is not that place's)
        active = {str(p["slug"]) for p in self.ledger.pending() if p["phase"] == "active"}
        strikes = self.ledger.strikes()
        windows: set[str] = set()
        pairs, usd = 0, 0.0
        for rolling, start in window_starts(now, self.owner.config, self.settings, self.windows_kept) if starts is None else starts:
            if start > self.listed_by_card.get(rolling.key, 0):
                continue
            if self.card_stopped(rolling.key, start) or self.watch_stops(rolling.key, start):
                continue  # 1.155.24: its card's own loss line stopped it for the day — not waiting to be placed (card_loss_text says the stop; 1.155.60: Watch.line its own)
            slug = window_slug(rolling, start)
            if core.PROTOCOL_SKIPS and not self.settings.predict_protocol and core.protocol_of(slug) == core.PREDICT_PROTOCOL:
                continue  # 1.155.51: on Predict's new protocol, its switch off — passed over (protocol_line says them), not waiting to be placed
            if self.skipped.get(slug, "").startswith(SKIPPED_MARKET):
                continue  # ...nor one passed over for what its market says: a fee, a question of another time, not open to orders (skipped_line says it)
            stood = None  # (1.155.56: the prices of the round with a pair resting or filled, read once, for a level with none on its place)
            # (round_levels: 1.155.4, one kept as placed under another ladder (PREOPEN_KEEP_PLACED) has nothing more to be placed in it)
            for level, (price, shares) in self.levels_due(slug, rolling.key, start, now).items():
                key = slug if level == 0 else f"{slug}#{level}"
                if key in active or strikes.get(key, 0) >= MAX_ATTEMPTS:
                    continue
                if ((held := self.ledger.rows.get(key)) is not None
                        and (has_fill(held) and not self.makes_room(held, float(price)) or refused_pair(held) and start - now < REFUSED_RETRY_AHEAD_MS)):
                    continue  # (1.154.65: refused, and not to be quoted again — it was counted here as waiting for a placement that never came)
                if stood is None:
                    stood = {whole_quote(p)[0] for p in self.ledger.window_rows(slug) if p["phase"] == "active" or has_fill(p)}
                if float(price) in stood:
                    continue  # 1.155.56: its price rests or has filled in this round under another name (holds_price): not quoted again
                windows.add(slug)
                pairs += 1
                usd += 2 * float(price) * float(shares)
        return len(windows), pairs, usd

    def listed_line(self, quoted_to: dict[str, int], due: set[str]) -> str:
        """How far each card's rounds are listed and quoted, for the status. ``quoted_to``: card -> its latest round with a quote resting;
        ``due``: the cards with a round to look for now (window_starts). 1.130.4: a card by card, so that one never found stands out. 1.155.52
        (the owner's /preopen of 12-26, a weekend's): 29 cards each said 还没见到已发布的场次, and none of them had a round that was looked for —
        the weekend's are left alone. Those say so, in one phrase; the ones looked for and not seen, in another."""
        now, cards = self.now(), sorted(self.settings.markets)
        if not cards:
            return "没选卡：不挂新场次（控制台“预挂哪几张卡”一键全关；再点亮一张就恢复）"
        until = lambda ms: f"{when(ms, now)}（开场前 {(ms - now) / 60_000:.0f} 分钟）"
        unseen, idle = "还没见到已发布的场次", "眼下没有要挂的场次"
        if len(cards) == 1:
            far = max(quoted_to.values(), default=0)
            return (f"已发布到 {until(self.listed_until_ms)}" if self.listed_until_ms > now else unseen if cards[0] in due or far else idle) \
                + (f"，挂到 {day_hms(far, now)}" if far else "")
        said, missing, none = [], [], []
        for key in cards:
            listed, quoted = self.listed_by_card.get(key, 0), quoted_to.get(key)
            if listed > now or quoted:
                said.append((f"{key} 发布到 {until(listed)}" if listed > now else f"{key} {unseen}") + (f"，挂到 {day_hms(quoted, now)}" if quoted else ""))
            else:
                (missing if key in due else none).append(key)
        if len(missing) == len(cards):
            return f"各卡：都{unseen}"
        if len(none) == len(cards):
            return "各卡：眼下都没有要挂的场次"
        if missing:
            said.append("、".join(missing) + f" {unseen}")
        if none:
            said.append(("、".join(none) + " " if len(none) <= 3 else f"其余 {len(none)} 张") + idle)
        return "各卡：" + "；".join(said)

    STATUS_PARTS = ("timing_line", "unquotable", "unplaced", "surge_line", "loss_text", "risk")  # what of the status goes through the records

    async def status_ready(self) -> None:
        """1.155.55: the parts of the status that go through the records, worked out ahead of it, a turn of the event loop each: in one
        piece the text held it 0.15 s at 70,000 records (0.4 before), and a round's withdrawal due just then waited. For the status()
        called right after this, with nothing run in between: it takes them (``status_made``)."""
        made = {}
        for name in self.STATUS_PARTS:
            made[name] = getattr(self, name)()
            await asyncio.sleep(0)
        self.status_made = made

    def status(self) -> str:
        # 1.154.20: the counts in one pass and from the ledger's own (Ledger.pending, windows, strikes) — the status walked every
        # record a dozen times (39,000: 0.2 s on the event loop), and the control page asked for it every five seconds
        made = self.__dict__.pop("status_made", None) or {}
        part = lambda name, *args: made[name] if name in made else getattr(self, name)(*args)
        total, resting = len(self.ledger.rows), 0
        cleared = total - sum(1 for p in self.ledger.pending() if not p.get("accounted"))
        reserved = part("risk")
        spent, refused, again = part("unquotable")
        quoted_to: dict[str, int] = {}  # card -> the latest window with a quote resting (the first level's, the deeper ones wait for the start)
        early = 0  # ...and those signed, before a setting changed, to leave the book earlier than the settings say now (resumable, 1.154.54)
        expiry_of = {key: self.settings.timing(key).expiry_seconds for key, _ in self.settings.own}  # (1.154.75: every card with its own; 1.155.17: any card)
        # 1.155.4: ...and those resting as placed though the settings say otherwise now (PREOPEN_KEEP_PLACED, kept_how): at another
        # price, size or level than the ladder's (and the windows they hold as they are), or signed to expire later; the last of their starts
        kept_ladder = kept_expiry = kept_until = 0
        kept_windows: set[str] = set()
        for p in self.ledger.pending():  # (one pass for the resting ones: their count, and each card's latest)
            if p["phase"] == "active":
                resting += 1
                if p.get("key"):
                    quoted_to[p["key"]] = max(quoted_to.get(p["key"], 0), int(p.get("start_ms") or 0))
                if 0 < int(p.get("expires") or 0) < int(p.get("start_ms") or 0) // 1000 - expiry_of.get(p.get("key"), self.settings.expiry_seconds):
                    early += 1
                if self.kept and (how := self.kept_how(p)):
                    kept_until = max(kept_until, int(p.get("start_ms") or 0))
                    if how != "expiry":
                        kept_ladder += 1
                        kept_windows.add(window_of(p))
                    else:
                        kept_expiry += 1
        starts = window_starts(self.now(), self.owner.config, self.settings, self.windows_kept)  # the rounds looked for now, once for both below
        windows_left, pairs_left, usd_left = part("unplaced", starts)
        shut_cards = {h: "、".join(r.coin for r in core.preopen_cards() if getattr(r, "hours", "") == h and r.key in self.settings.markets) for h in SHUT_TEXT}  # 1.150.1: the cards a shut keeps back
        quiet = open_quiet_ms(self.settings) // 60_000  # 1.151.1: the minutes in force (the first window after an open always)
        cme_next = next(iter(core.cme_shuts(self.now(), self.now() + 5 * core.DAY_MS)), None) if shut_cards["cme"] else None  # CME's shut now in force, or the next
        def beside(p: dict) -> str:  # 1.154.81: a refused level's market bids and the balance when it was refused (refusal_context)
            ctx = next((o["refused_ctx"] for o in p["orders"].values() if o.get("refused_ctx")), None)
            return f"（这场两边挂单合计 ${ctx['usd']:,.0f}，余额 ${ctx['balance']:,.0f}）" if ctx else ""
        named = lambda ps: "、".join(str(p.get("name") or window_of(p)) + level_said(p) + beside(p)
                                    for p in ps[:3]) + ("…" if len(ps) > 3 else "")
        # (1.154.65: why Predict refused them, by kind, the most first — it said "post-only 会吃单等" whatever the answers were)
        reasons = lambda ps: "按原因：" + "、".join(f"{why} {n} 档" for why, n in collections.Counter(refusal_words(p) or "没说原因" for p in ps).most_common(4))
        why = (self.hold() or self.budget_problem()) if self.alive else ""
        state = ("已停止" if not self.alive else f"收尾中（{self.winding}）：不再新挂，挂着的单分批撤完、成交核对完、已成交的场次都出结果结算完就自动停止" if self.winding
                 else f"暂停，{why}" if self.blocked() else "运行")
        bulk = self.bulk_line()
        busy = bool(self.winding or self.bulk_progress.get("total"))  # under way: right under the state line, else at the end
        listed = self.listed_line(quoted_to, {rolling.key for rolling, _ in starts})
        held = [k for k, (_, c) in self.parked.items() if not c.get("deep_wait")]  # (1.154.94: a listing's deeper levels' seconds apart)
        room = self.room_line()
        soon = ("，新发布的先挂，其余按开场先后补挂中" + (f"（在等的 {len(held)} 档除外）" if held else "") if state == "运行"
                else "，恢复后再挂：新发布的先挂，其余按开场先后" if self.alive and not self.winding else "，不再挂")  # 1.155.51: (补挂中 was said through a pause)
        # 1.155.51 (the walk-through of 12-25): the lines below that say why they wait — "见暂不新挂" was said whatever it was, and with the
        # balance short or a stock halted there is no such line. "最近问题": a level dearer than the first one's own check, or an error
        waits = ("开头的状态" if state != "运行" else
                 "、".join(f"“{x}”" for x, said in (("暂不新挂", why), ("等余额", room), ("股票卡暂停", self.card_holds)) if said) or "“最近问题”")
        return (f"开盘前自动预挂：{state}\n" + (bulk + "\n" if busy else "") +
                f"{' / '.join(sorted(self.settings.markets)) or '没选卡'}：两边各 {levels_text(self.settings)}；"
                f"扫描 {self.settings.poll:g} 秒，"
                + ("挂 24 小时内已发布的全部场次" if self.settings.ahead_minutes >= 1440 else f"只挂 {self.settings.ahead_minutes} 分钟内开始的场次") + "\n"
                f"撤单：开场前 {self.settings.cancel_seconds} 秒发出，之后到开场前 {self.settings.expiry_seconds} 秒到期为止每 {SPRINT_MS // 1000} 秒催一次；"
                f"{entry_words(self.settings)}"
                + f"；股票卡开盘、午后头 {quiet} 分钟内开始的场次不挂"
                + (f"；{shut_cards['cme']}休市（{SHUT_TEXT['cme']}）期间的场次不挂" + f"、重开后头 {quiet} 分钟内开始的也不挂"
                   + (f"（北京时间 {when(cme_next[0], self.now())}–{when(cme_next[1], cme_next[0])}）" if cme_next else "") if shut_cards["cme"] else "")
                + "".join(f"；{rules_of(key).name} 那一场不挂（结果偏{rules_of(key).word}）" for card, keys in LEANING_RULES.items()
                          if card in self.settings.markets for key in keys)
                + (f"；{shut_cards['us']}{us_hours_words(self.settings, quiet)}" if shut_cards["us"] else "")  # the end's date only when not the start's
                + self.weekend_line() + self.off_hours_line() + "\n"
                + own_lines(self.settings) + part("surge_line") + self.watch.line() +  # 1.152.0 / 1.154.37: BTC 5-minute's own; 1.154.75 ETH 5- and 15-minute's too; 1.155.60: its watch
                f"已记录 {len(self.ledger.windows)} 场、{total} 条（{resting} 条挂着，{cleared} 条已结清）"
                + (f"；挂着的里面 {early} 条是改设置前签的，到期时间签在单里改不了：它们最晚在原来签的到期时间离场（比现在的设置早），排队位置保留，新挂的按现在的设置" if early else "")
                + (f"；挂着的里面 {kept_ladder + kept_expiry} 条跟现在的设置不一样、按挂出去时的样子留着（“改设置只对新挂的生效”开着）："
                   + "，".join(x for x in (f"{kept_ladder} 条是价格、份数或档位不同（它们所在的 {len(kept_windows)} 场保持原样、不补新档）" if kept_ladder else "",
                                           f"{kept_expiry} 条是到期时间签得比现在的设置晚" if kept_expiry else "") if x)
                   + f"；都按现在的撤单时间撤，最晚的一场 {when(kept_until, self.now())} 开场，之后挂着的就都是现在的设置；想让它们马上按现在的设置重挂，把那一项关掉"
                   if kept_ladder + kept_expiry else "")
                + (f"，另有 {self.ledger.archived_count} 条已归档（结束超过 {ARCHIVE_AFTER_MS // core.DAY_MS} 天、已撤且没成交的；复盘页照常统计"
                   + (f"；其中开场超过 {PURGE_AFTER_MS // core.DAY_MS} 天的 {self.ledger.purged_count} 条只留计数、明细已删" if self.ledger.purged_count else "")  # (1.155.10: purge_archive)
                   + "）" if self.ledger.archived_count else "") + "，"
                f"队列 {rounds_text([*self.queued_keys(), *self.parked])}" + (f"（{rounds_text(held)}在等，见{waits}）" if held else "")
                + (f"（{len(self.parked) - len(held)} 档是刚发布场次的深档，第 1 档先挂，{FRESH_DEEP_WAIT_MS // 1000} 秒后再挂）" if len(self.parked) > len(held) else "") + f"；{listed}"
                + (f"；本次启动接管 {count_text(len(self.resumed_windows), self.resumed)}" if self.resumed else "")
                + (f"（其中 {self.relevelled} 档在档位表里换了位置、价格份数没变：挂单留着，排队位置不丢）" if self.relevelled else "")
                + (f"；重新报价 {count_text(len(self.requoted_windows), self.requoted)}" if self.requoted else "") + "\n"
                f"预留 {reserved:.2f}U{f' / 限额 {self.settings.max_open_usd:.12g}U' if self.settings.max_open_usd else '，不设上限'}（本模式自己的账：Predict 不锁定挂单资金，和原策略的持仓+挂单上限各算各的；撤掉的场次在撤单 {LATE_FILL_MS // 1000} 秒后读到一份没成交才释放）"
                + part("loss_text")
                + self.card_loss_text()
                + self.recon.line(self.reconciling())
                + (f"\n已发布未挂：{windows_left} 场 {pairs_left} 档，约 {usd_left:.0f}U" + (f"；预挂资金上限调到 {reserved + usd_left:.0f}U 以上可全部挂上" if self.settings.max_open_usd else soon) if pairs_left else "")
                + room
                + self.finals_line()
                + self.speed_line(pairs_left)
                + self.speed_test_line()
                + (f"\n请求约 {self.request_rate():.1f} 次/秒（最近一分钟）；" if self.request_rate() is not None else "\n")
                + self.pace_line()
                + f"账户快照每 {self.account_interval_s():.0f} 秒（{self.account_pages} 页挂单" + self.page_rows_note()
                + (f"，⚠️ 快到一次能读完的 {self.pages_near:,} 页，超过就不能挂新单" if self.pages_near else "")
                + (f"，上次读了 {self.account_read_s:.0f} 秒" if self.account_read_s >= 1 else "")
                + (f"，{self.snapshot_where}" if self.snapshot_where else "") + "）"
                + f"\n扫描：{other_day(self.scan_note_ms, self.now()) + self.scan_note if self.scan_note else '还没扫过'}（发布探测每 {LISTING_PROBE_S:g} 秒，预计发布前后每 {FAST_POLL_S:g} 秒；"
                + ("分类应答自带下单字段，发现即下单" if self.category_full else "分类应答不带下单字段，每场多读一次详情" if self.category_full is False else "还没读过发布")
                + (f"；冲刺中：{'、'.join(sorted(k for k, t in self.awaiting.items() if 0 <= self.now() - t <= LISTING_LATE_MS))} 的下一场已进范围、等发布"
                   if any(0 <= self.now() - t <= LISTING_LATE_MS for t in self.awaiting.values()) else "") + "）"
                + self.faults_line()
                + f"\n最近问题：{self.error_text()}"
                + self.protocol_line()
                + (f"\n{self.allowance_note}" if self.allowance_note else "")
                + (f"\n{unwritten}" if (unwritten := self.unwritten_text(self.now())) else "")
                + (f"\n暂不新挂：{why}" if why and state == "运行" else "")
                + self.weekend_now()
                + (f"\n账户另有 {self.unmanaged} 笔本程序没记录的挂单（手工挂的或旧版本留下的）：不计入预挂限额，也不挡预挂"
                   + ("；其中挂在本机器人市场上的，原策略 2 分钟后自动撤掉（LIVE_ORPHAN_CANCEL）" if getattr(self.owner.config, "live_orphan_cancel", True) else "") if self.unmanaged else "")
                + ("\n股票卡暂停：" + "；".join(self.card_holds.values()) if self.card_holds else "")
                + (f"\n{unguarded}" if (unguarded := self.unguarded_text()) else "")
                + ("\n发布节奏（每张卡一场一次：15 分钟卡每刻钟、5 分钟卡每 5 分钟、小时卡每小时、日卡每天；预计前后每秒扫一次）：" + "；".join(f"{key} 上次 {day_hms(at, self.now())}，下次预计 {day_hms(at + cycle_ms(key), self.now())}" for key, at in sorted(self.listed_at.items()))
                   if self.listed_at else "")
                + self.skipped_line()
                + (f"\n不再报价：{len(spent)} 档失败满 {MAX_ATTEMPTS} 次（单边没确认、一边被撤或过期），如 {named(spent)}" if spent else "")
                + (f"\n不再报价：{len(refused)} 档被 Predict 拒绝——{reasons(refused)}；如 {named(refused)}"
                   f"（开场前 {REFUSED_RETRY_AHEAD_MS // 60_000} 分钟内的、或这一档已经试满 {MAX_ATTEMPTS} 次的不再重挂）" if refused else "")
                + self.taken_off_line()
                + (f"\n被拒后等重挂：{len(again)} 档——{reasons(again)}；被拒 {REFUSED_RETRY_MS // 60_000} 分钟后再挂一次（每档最多 {MAX_ATTEMPTS} 次），如 {named(again)}"
                   if again else "")
                + (f"\n{refusal}" if (refusal := self.refusal_line()) else "") + "\n"
                f"实测：{part('timing_line')}" + ("" if busy else "\n" + bulk))
