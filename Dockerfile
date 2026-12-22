FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STATE_DB=/data/bot.sqlite3

WORKDIR /app
# 1.155.14 (outside audit E6): every package pinned, its files' hashes checked — requirements.txt names the two the bot uses,
# requirements.lock.txt (pip-compile --generate-hashes, Python 3.12: the command is at its top) the whole tree under them. A build
# installs the same files each time; a dependency's new release, or a file replaced on the index, does not get in unseen.
# Regenerate the lock whenever requirements.txt changes.
COPY requirements.lock.txt coincurve.lock.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock.txt
# 1.154.22: the native secp256k1 library for the orders' signatures — eth-keys uses it when it is there: 0.45 ms an order where its
# own pure-Python curve takes 3.4 ms (the same signature, byte for byte), every one of them on the bot's one event loop. Only a
# ready-made wheel, and the build goes on without it when none fits this machine: the bot then signs as before. (1.155.14: its
# hash checked too, coincurve.lock.txt)
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r coincurve.lock.txt || echo "coincurve: no wheel for this platform, signing in pure Python"
COPY main.py live.py preopen.py rules.py ./
# 1.155.41: the four files' bytecode, made here and kept in the image the bot runs from. That image carried none (the test stage
# compiled them and its files stay in that stage; PYTHONDONTWRITEBYTECODE above keeps a start from writing any): every start
# compiled 62,000 lines of source before its first line ran — 2 s measured, and 136 MB resident after it where 41 MB is with the
# bytecode there (the compiler's memory, freed and not handed back). Checked against each file's contents, not its time
# (checked-hash): a builder that resets the files' times leaves it valid, and a changed file is compiled as before.
RUN python -m compileall -q --invalidation-mode checked-hash main.py live.py preopen.py rules.py

# Offline suites (no network, no token, no key): a failing test fails the build instead of shipping.
# The suites' browser (Chromium) and Node parts are skipped here — neither is installed: run_all.py names each suite whose part
# was skipped. They are run before every deploy outside the image (REQUIRE_BROWSER=1, TESTING.md).
# 1.155.18 (the sixth outside audit, P3-11): in a stage of their own — the image the bot runs from carries the code alone (the tests
# were copied in a layer of it and removed in the next: still there, in its history), and is built only once they pass (.tested)
# 1.155.30 (the eighth outside audit, 12-17): and only with the native signer in place — the coincurve step above goes on without
# its wheel (a platform without one, or a failed download), and the bot then signed every order in pure Python, 3.4 ms on the event
# loop instead of 0.45, said only on /diag. A build that lost it stops here; the version running keeps running.
FROM base AS test
COPY tests ./tests
RUN python -c "import eth_keys, sys; b = type(eth_keys.KeyAPI().backend).__name__; print('signer:', b); sys.exit(0 if b.lower().startswith('coincurve') else 'coincurve missing: orders would be signed in pure Python')"
# (1.155.41: no compiling here — the suites run on the bytecode made above, the same the image carries, and test_bytecode
# checks it against the source)
RUN python tests/run_all.py && touch /app/.tested

FROM base
COPY --from=test /app/.tested /app/.tested
CMD ["python", "-u", "main.py"]

