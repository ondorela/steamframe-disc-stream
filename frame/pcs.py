"""Windows PC 側サーバーとの通信。何台あっても、全部のディスクを 1 つの一覧にまとめる。"""
import json
import os
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from i18n import t

HERE = Path(__file__).resolve().parent


def servers():
    """[(接続先, 名前)]。環境変数 DISC_SERVER (カンマ区切り) か servers.txt から読む。1 行は「IP アドレス 名前」で、名前は省ける"""
    text = os.environ.get("DISC_SERVER", "").replace(",", "\n")
    if not text and (HERE / "servers.txt").exists():
        text = (HERE / "servers.txt").read_text("utf-8-sig")
    found = []
    for line in text.splitlines():
        address, _, name = line.strip().partition(" ")
        if address and not address.startswith("#"):
            found.append(("http://" + (address if ":" in address else address + ":8787"), name.strip()))
    return found


SERVERS = servers()


class ServerError(Exception):
    def __str__(self):
        return t(super().__str__())


def request(base, path, body=None, timeout=60):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data, {"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        try:
            text = json.loads(text)["error"]
        except (ValueError, KeyError, TypeError):
            pass
        raise ServerError(text or f"サーバーエラー ({e.code})") from e


def call(disc, path, body=None):
    """そのディスクが入っている PC を呼ぶ"""
    try:
        return request(disc["base"], path, body)
    except (OSError, ValueError) as e:
        raise ServerError(f"PC との通信が切れました ({e})") from e


def discs(force, early=None):
    """全部の PC に同時に聞いて (ディスクの一覧, 画面に出す知らせ) を返す。電源の切れた PC は飛ばす。
    early を渡すと、返事の遅い PC を待つ間に、届いた分の一覧で呼ぶ"""
    if not SERVERS:
        return [], t("servers.txt に PC の IP アドレスを書いてください。")

    def ask(server):
        base, name = server
        try:
            request(base, "/api/status", timeout=3)
            return [{**d, "base": base, "pc": name or d.get("pc") or base[7:]} for d in request(base, "/api/discs" + ("?force" if force else ""))]
        except ServerError as e:
            return e  # 届いたが断られた。理由を画面に出す
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(len(SERVERS)) as pool:
        jobs = [pool.submit(ask, s) for s in SERVERS]
        for _ in as_completed(jobs):
            answers = [j.result() if j.done() else None for j in jobs]
            if early and any(isinstance(a, list) and a for a in answers) and not all(j.done() for j in jobs):
                early(merge(answers)[0])
    return merge(answers)


def merge(answers):
    found, seen, notes = [], set(), []
    for (base, name), answer in zip(SERVERS, answers):
        if isinstance(answer, ServerError):
            notes.append(f"{name or base[7:]}: {answer}" if len(SERVERS) > 1 else str(answer))
        elif answer:
            # 同じ PC の IP アドレスが 2 つ書いてあるときは、先に書いたほうだけを使う
            ids = {d.get("server") or base for d in answer}
            if not ids & seen:
                seen |= ids
                found += answer
    if all(a is None for a in answers):
        notes.append(t("PC に接続できません。PC の電源とログオンを確認してください。"))
    elif not found and not notes:
        notes.append(t("光学ドライブが見つかりません。"))
    if len(seen) < 2:
        for d in found:
            d["pc"] = ""  # 1 台だけなら、PC の名前は出さない
    return found, "\n".join(notes)
