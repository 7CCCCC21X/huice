FROM python:3.12-slim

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
COPY tests ./tests

# Offline suites (no network, no token, no key): a failing test fails the build instead of shipping.
# The headless-browser check in tests/test_web.py is skipped here because Chromium is not installed.
RUN python -m py_compile main.py live.py preopen.py rules.py && python tests/run_all.py && rm -rf tests

CMD ["python", "-u", "main.py"]

