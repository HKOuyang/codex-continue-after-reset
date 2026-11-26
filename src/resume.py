import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time
import uuid

APP = "Codex Continue After Reset"
# Keep earlier selections available after the app rename.
SUPPORT = Path.home() / "Library" / "Application Support" / "Quota Reprise"
CODEX_IN_BUNDLE = Path("Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")
PROMPT = (
    "Continue the unfinished task from where the Codex usage limit interrupted you. "
    "Use the existing work and verify what remains before repeating any steps. "
    "Finish the requested deliverables and report the result, or ask me if you need input or approval."
)
ARMED = {"armed", "waiting", "running", "sending"}
SOURCE_KINDS = ["vscode", "appServer", "cli", "exec"]
USAGE_MESSAGE = re.compile(
    r"\b(?:you(?:'ve| have)? (?:hit|reached) (?:your |the )?(?:codex )?usage limit|"
    r"usage limit (?:reached|exceeded)|usage_limit_reached|usage_limit_exceeded)\b",
    re.IGNORECASE,
)


class Problem(Exception):
    pass


class RPCError(Problem):
    pass


def find_codex():
    for directory in (Path("/Applications"), Path.home() / "Applications"):
        for name in ("ChatGPT.app", "Codex.app"):
            executable = directory / name / CODEX_IN_BUNDLE
            if executable.is_file() and os.access(executable, os.X_OK):
                return executable
    raise Problem("Install the ChatGPT desktop app with Codex in your Applications folder.")


class AppServer:
    def __enter__(self):
        executable = find_codex()
        env = os.environ.copy()
        for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_THREAD_ID"):
            env.pop(key, None)
        env["PATH"] = f"{executable.parent}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        self.proc = subprocess.Popen(
            [str(executable), "app-server", "--listen", "stdio://"],
            cwd=Path.home(), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.proc.stdout, selectors.EVENT_READ)
        self.buffer = b""
        self.sequence = 0
        self.events = []
        try:
            self.call("initialize", {
                "clientInfo": {"name": "quota_reprise", "title": APP, "version": "1.0"},
                "capabilities": {"experimentalApi": True, "optOutNotificationMethods": [
                    "item/agentMessage/delta", "item/commandExecution/outputDelta",
                    "item/reasoning/textDelta", "item/reasoning/summaryTextDelta",
                ]},
            })
            self.send({"method": "initialized"})
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_):
        self.selector.close()
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdout.close()

    def send(self, message):
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def receive(self, deadline):
        while b"\n" not in self.buffer:
            if not self.selector.select(max(0, deadline - time.monotonic())):
                raise TimeoutError("Codex did not respond in time.")
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            if not chunk:
                raise Problem("The Codex connection closed. Check that ChatGPT is signed in.")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def call(self, method, params=None, timeout=25):
        self.sequence += 1
        request = {"id": self.sequence, "method": method}
        if params is not None:
            request["params"] = params
        self.send(request)
        deadline = time.monotonic() + timeout
        while True:
            message = self.receive(deadline)
            if "method" not in message and message.get("id") == self.sequence:
                if "error" in message:
                    raise RPCError(message["error"].get("message", "Codex rejected the request."))
                return message["result"]
            if "method" in message and ("id" in message or message["method"] == "turn/completed"):
                self.events.append(message)


@contextlib.contextmanager
def state_lock(name):
    SUPPORT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (SUPPORT / (name + ".lock")).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def read_state():
    try:
        return json.loads((SUPPORT / "state.json").read_text())
    except FileNotFoundError:
        return {"jobs": {}, "health": ""}


@contextlib.contextmanager
def change_state():
    with state_lock("state"):
        state = read_state()
        yield state
        with tempfile.NamedTemporaryFile(mode="w", dir=SUPPORT, delete=False) as f:
            tmp = Path(f.name)
            try:
                json.dump(state, f)
                f.flush()
                os.fsync(f.fileno())
                os.replace(tmp, SUPPORT / "state.json")
            finally:
                tmp.unlink(missing_ok=True)


def update(job, status, detail, **fields):
    with change_state() as state:
        entry = state["jobs"].get(job["id"])
        if not entry or entry["selection"] != job["selection"]:
            return False
        entry.update(status=status, detail=detail, **fields)
        return True


def health(detail):
    with change_state() as state:
        state["health"] = detail


def current_account(server):
    result = server.call("account/read", {"refreshToken": False})
    account = result.get("account") or {}
    if account.get("type") != "chatgpt" or not result.get("userId"):
        raise Problem("Sign in to Codex with ChatGPT to use your included allowance.")
    return result


def fingerprint(account, quota):
    identifier = quota.get("accountId")
    if not identifier:
        workspace = account.get("workspaceRouting") or {}
        identifier = workspace.get("accountId") or account["account"].get("workspaceName")
    return hashlib.sha256(json.dumps([account["userId"], identifier]).encode()).hexdigest()


def limits(result):
    snapshots = dict(result.get("rateLimitsByLimitId") or {})
    base = result.get("rateLimits") or {}
    snapshots.setdefault(base.get("limitId") or "codex", base)
    return snapshots


def quota_gate(result, model=None):
    snapshots = limits(result)
    base = snapshots.get("codex")
    if not base:
        return False, "Waiting for the included Codex allowance to be reported."
    # A model may have its own usage windows in addition to the shared account windows.
    applicable = [base] + [
        entry for name, entry in snapshots.items()
        if name != "codex" and model
        and model in {name, entry.get("normalModelSlug"), entry.get("limitId")}
    ]
    windows = [bucket[key] for bucket in applicable for key in ("primary", "secondary") if bucket.get(key)]
    if not windows or any(not isinstance(w.get("usedPercent"), int) for w in windows):
        return False, "Waiting for a complete usage reading from Codex."
    full = [w for w in windows if w["usedPercent"] >= 100]
    timestamps = [w.get("resetsAt") for w in full]
    if full:
        future = max((t for t in timestamps if isinstance(t, int)), default=0)
        if future > time.time():
            return False, "Waiting for usage reset · " + time.strftime("%a %d %b, %H:%M", time.localtime(future))
        return False, "Waiting for Codex to report a refreshed allowance."
    if result.get("ordinaryUsageAllowed") is False or any(
        bucket.get("spendControlReached") or bucket.get("rateLimitReachedType") for bucket in applicable
    ):
        return False, "Waiting for Codex to allow ordinary usage."
    return True, ""


def latest(server, thread_id, timeout=25):
    try:
        rows = server.call("thread/turns/list", {
            "threadId": thread_id, "limit": 1, "sortDirection": "desc", "itemsView": "summary",
        }, timeout=timeout)["data"]
    except RPCError as error:
        if not any(term in str(error).lower() for term in ("legacy", "unsupported", "not supported", "unknown method")):
            raise
        rows = server.call("thread/read", {"threadId": thread_id, "includeTurns": True},
                           timeout=timeout)["thread"]["turns"][-1:]
    return rows[0] if rows else None


def classification(turn):
    if not turn:
        return "No saved turn", False
    status = turn.get("status")
    if status == "inProgress":
        return "In progress", True
    error = turn.get("error") or {}
    final = any(
        item.get("type") == "agentMessage" and item.get("phase") == "final_answer"
        for item in turn.get("items", [])
    )
    limit_hit = (error.get("codexErrorInfo") == "usageLimitExceeded"
                 or bool(USAGE_MESSAGE.search(error.get("message") or "")))
    if status in {"failed", "interrupted"} and limit_hit and not final:
        return "Stopped at usage limit", True
    # A separate App Server reads a live turn from disk as interrupted until it has a terminal event.
    if status == "interrupted" and turn.get("startedAt") and not turn.get("completedAt") and not error and not final:
        return "In progress", True
    return {
        "completed": "Completed", "failed": "Stopped with an error", "interrupted": "Interrupted",
    }.get(status, "Unavailable"), False


def list_params():
    return {"archived": False, "currentAccountOnly": True, "sourceKinds": SOURCE_KINDS}


def selectable(thread):
    return (
        thread.get("modelProvider") == "openai" and bool(thread.get("path"))
        and not thread.get("ephemeral") and not thread.get("parentThreadId")
    )


def display_title(thread):
    raw = thread.get("name") or thread.get("preview") or "Untitled chat"
    return " ".join(raw.split())[:180] or "Untitled chat"


def snapshot(search):
    state = read_state()
    result = {"jobs": list(state["jobs"].values()), "health": state["health"], "chats": [], "windows": []}
    with AppServer() as server:
        current_account(server)
        try:
            quota = server.call("account/rateLimits/read", timeout=10)
            base = limits(quota).get("codex", {})
            result["windows"] = [base[key] for key in ("primary", "secondary") if base.get(key)]
            result["quotaNote"] = quota_gate(quota)[1]
        except (Problem, TimeoutError):
            result["quotaNote"] = "Usage currently unavailable."
        filters = {**list_params(), "limit": 60, "sortKey": "recency_at"}
        if search.strip():
            filters["searchTerm"] = search.strip()
        threads = server.call("thread/list", filters)["data"]
        for thread in threads:
            if not selectable(thread):
                continue
            try:
                status, eligible = classification(latest(server, thread["id"], timeout=6))
            except RPCError:
                status, eligible = "History unavailable", False
            except TimeoutError:
                result["health"] = "Codex stopped responding while loading chats. Use Refresh to try again."
                break
            result["chats"].append({
                "id": thread["id"], "title": display_title(thread), "cwd": thread.get("cwd", ""),
                "status": status, "eligible": eligible,
            })
    return result


def arm(thread_id):
    with AppServer() as server:
        account = current_account(server)
        quota = server.call("account/rateLimits/read")
        rows = server.call("thread/list", {**list_params(), "includedThreadIds": [thread_id]})["data"]
        if len(rows) != 1 or rows[0]["id"] != thread_id or not selectable(rows[0]):
            raise Problem("This chat is unavailable in the current local Codex account.")
        thread = rows[0]
        turn = latest(server, thread_id)
        label, eligible = classification(turn)
        if not eligible:
            raise Problem("This chat is no longer in progress or stopped by a usage limit.")
        with change_state() as state:
            old = state["jobs"].get(thread_id)
            if old and old["status"] in ARMED:
                return
            if old and old.get("uncertainTurn") == turn["id"]:
                raise Problem("Check this chat in Codex. The previous send could not be confirmed.")
            state["jobs"][thread_id] = {
                "id": thread_id, "title": display_title(thread), "cwd": thread.get("cwd", ""),
                "turn": turn["id"], "selection": str(uuid.uuid4()), "account": fingerprint(account, quota),
                "status": "armed", "detail": label, "armedAt": int(time.time()), "retryAt": 0,
            }


def disarm(thread_id):
    with change_state() as state:
        entry = state["jobs"].get(thread_id)
        if entry and entry["status"] in {"sending", "running"}:
            raise Problem("The continuation is already in progress. You can stop future retries after it returns.")
        if entry and entry.get("uncertainTurn"):
            raise Problem("The earlier send could not be confirmed. The companion will wait for a newer chat turn.")
        state["jobs"].pop(thread_id, None)


def finish(job, turn):
    label, eligible = classification(turn)
    if label == "Stopped at usage limit" and eligible:
        update(job, "waiting", "The resumed turn reached the limit. Waiting to check again.",
               turn=turn["id"], retryAt=int(time.time()) + 300)
    elif turn.get("status") == "completed":
        update(job, "done", "Continuation completed.")
    else:
        update(job, "attention", "Continuation stopped. Open the chat to see the result.")


def follow(server, job, turn_id):
    while True:
        try:
            event = server.events.pop(0) if server.events else server.receive(time.monotonic() + 45)
        except TimeoutError:
            continue
        params = event.get("params") or {}
        method = event.get("method")
        if method == "turn/completed" and params.get("threadId") == job["id"]:
            turn = params.get("turn") or {}
            if turn.get("id") == turn_id:
                finish(job, turn)
                return
        if method and "id" in event:
            if not params.get("threadId") or params.get("threadId") == job["id"]:
                update(job, "attention", "Codex requested approval or input. Open the chat to continue.")
                try:
                    server.send({"id": event["id"], "error": {
                        "code": -32000, "message": "Background continuation requires interaction in Codex.",
                    }})
                    server.call("turn/interrupt", {"threadId": job["id"], "turnId": turn_id})
                except (Problem, OSError):
                    pass
                return


def inspect_job(server, job):
    thread_id = job["id"]
    try:
        rows = server.call("thread/list", {**list_params(), "includedThreadIds": [thread_id]})["data"]
        if len(rows) != 1 or rows[0]["id"] != thread_id or not selectable(rows[0]):
            update(job, "attention", "This local chat is no longer available in the signed-in account.")
            return None
        turn = latest(server, thread_id)
    except RPCError:
        update(job, "waiting", "Chat history is temporarily unavailable.")
        return None
    if job["status"] == "sending":
        update(job, "attention", "An earlier send could not be confirmed. Check the chat in Codex.",
               uncertainTurn=job["turn"])
        return None
    if job["status"] == "running":
        if turn and turn.get("id") == job.get("sentTurn") and turn.get("status") != "inProgress":
            finish(job, turn)
        else:
            update(job, "attention", "The background connection ended. Check the chat in Codex.")
        return None
    if not turn or turn.get("id") != job["turn"]:
        update(job, "done", "The chat changed after it was selected.")
        return None
    status, eligible = classification(turn)
    if not eligible:
        update(job, "done", "This turn no longer needs a quota retry · " + status)
        return None
    if status == "In progress":
        update(job, "armed", "Watching the current turn for a usage limit.")
        return None
    return rows[0]


def dispatch(server, job, thread, account):
    thread_id = job["id"]
    try:
        resumed = server.call("thread/resume", {"threadId": thread_id, "excludeTurns": True}, timeout=45)
    except RPCError as error:
        message = str(error).lower()
        if any(term in message for term in ("active writer", "another app", "thread-store conflict", "already has a writer")):
            update(job, "waiting", "Chat is open in another Codex client. Close it there to release it.")
        else:
            update(job, "attention", "Codex could not reopen the chat. Check it in Codex.")
        return False
    live = resumed["thread"]
    turn = latest(server, thread_id)
    if (live.get("status", {}).get("type") == "active" or not turn or turn["id"] != job["turn"]
            or classification(turn)[0] != "Stopped at usage limit"):
        update(job, "done", "The chat changed before the continuation could start.")
        return False
    quota = server.call("account/rateLimits/read")
    if fingerprint(account, quota) != job["account"]:
        update(job, "waiting", "Waiting for the ChatGPT account that selected this chat.")
        return False
    allowed, note = quota_gate(quota, resumed.get("model") or thread.get("model"))
    if not allowed:
        update(job, "waiting", note)
        return False
    # Record the send before it crosses the process boundary. Unknown outcomes are never retried.
    with change_state() as state:
        entry = state["jobs"].get(thread_id)
        if (not entry or entry["selection"] != job["selection"]
                or entry["status"] not in {"armed", "waiting"}):
            return False
        entry.update(status="sending", detail="Sending continuation…")
    try:
        result = server.call("turn/start", {
            "threadId": thread_id, "input": [{"type": "text", "text": PROMPT, "text_elements": []}],
            "parentTurnId": turn["id"], "rootTurnId": turn.get("rootTurnId") or turn["id"],
            "clientUserMessageId": str(uuid.uuid4()), "serviceTierForTurn": "default",
        })
    except RPCError:
        update(job, "attention", "Codex rejected the continuation. Open the chat to check what happened.",
               uncertainTurn=job["turn"])
        return True
    sent_turn = result["turn"]["id"]
    update(job, "running", "Continuation sent to this chat.", sentTurn=sent_turn)
    initial_turn = result["turn"]
    if initial_turn.get("status") in {"failed", "interrupted", "completed"}:
        finish(job, initial_turn)
    else:
        follow(server, job, sent_turn)
    return True


def tick():
    with state_lock("worker"):
        jobs = sorted(
            (job for job in read_state()["jobs"].values() if job["status"] in ARMED),
            key=lambda job: job["armedAt"],
        )
        if not jobs:
            return
        try:
            with AppServer() as server:
                account = current_account(server)
                quota = server.call("account/rateLimits/read")
                account_id = fingerprint(account, quota)
                health("")
                for job in jobs:
                    if job["account"] != account_id:
                        if job["status"] in {"armed", "waiting"}:
                            update(job, "waiting", "Waiting for the ChatGPT account that selected this chat.")
                        continue
                    if job.get("retryAt", 0) > time.time():
                        continue
                    thread = inspect_job(server, job)
                    if not thread:
                        continue
                    allowed, note = quota_gate(quota, thread.get("model"))
                    if not allowed:
                        update(job, "waiting", note)
                    elif dispatch(server, job, thread, account):
                        break
        except (Problem, OSError, TimeoutError, ValueError, KeyError) as error:
            if isinstance(error, Problem) and str(error).startswith(("Sign in", "Install the ChatGPT")):
                health(str(error))
            else:
                health("The background check could not reach Codex. It will try again automatically.")


def main():
    parser = argparse.ArgumentParser(prog=APP)
    parser.add_argument("action", choices=["snapshot", "arm", "disarm", "tick", "local-state"])
    parser.add_argument("value", nargs="?", default="")
    args = parser.parse_args()
    try:
        if args.action == "snapshot":
            output = snapshot(args.value)
        elif args.action == "arm":
            arm(args.value)
            output = {}
        elif args.action == "disarm":
            disarm(args.value)
            output = {}
        elif args.action == "local-state":
            output = read_state()
        else:
            tick()
            return
    except (Problem, OSError, ValueError, KeyError) as error:
        output = {"error": str(error) if isinstance(error, Problem) and not isinstance(error, RPCError)
                  else "Could not read or update Codex. Check your sign-in and try again."}
    print(json.dumps(output))


if __name__ == "__main__":
    main()
