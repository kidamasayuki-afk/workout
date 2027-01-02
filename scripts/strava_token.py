"""Strava のトークン管理。

アプリから許可し直したリフレッシュトークンは、STRAVA_CLIENT_SECRET を鍵にして
暗号化し .strava-token.enc に保存する（平文はログにもリポジトリにも残さない）。
ファイルが無ければ従来どおり Secrets の STRAVA_REFRESH_TOKEN を使う。
"""

import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ENC = ".strava-token.enc"
CIPHER = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-a", "-A",
          "-pass", "env:STRAVA_CLIENT_SECRET"]


def mask(value):
    if value:
        print("::add-mask::" + value, flush=True)


def save_refresh(token):
    out = subprocess.run(CIPHER + ["-salt"], input=token.encode(), capture_output=True, check=True).stdout
    with open(ENC, "wb") as f:
        f.write(out + b"\n")


def load_refresh():
    if os.path.exists(ENC):
        with open(ENC, "rb") as f:
            r = subprocess.run(CIPHER + ["-d"], input=f.read().strip(), capture_output=True)
        if r.returncode == 0 and r.stdout:
            return r.stdout.decode()
        print("::warning::保存済みトークンを復号できないため、Secrets の値を使います")
    return os.environ.get("STRAVA_REFRESH_TOKEN")


def _exchange(**data):
    for k in ("STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET"):
        if not os.environ.get(k):
            sys.exit("環境変数 %s が設定されていません" % k)
    data.update(client_id=os.environ["STRAVA_CLIENT_ID"], client_secret=os.environ["STRAVA_CLIENT_SECRET"])
    req = urllib.request.Request("https://www.strava.com/oauth/token",
                                 data=urllib.parse.urlencode(data).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit("Strava の認証に失敗しました（HTTP %s）" % e.code)
    mask(res.get("access_token"))
    mask(res.get("refresh_token"))
    return res


def authorize(code):
    """アプリから渡された認可コードをトークンに換えて保存する。"""
    mask(code)
    res = _exchange(code=code, grant_type="authorization_code")
    save_refresh(res["refresh_token"])


def get_token():
    cur = load_refresh()
    if not cur:
        sys.exit("Strava のリフレッシュトークンがありません")
    mask(cur)
    res = _exchange(refresh_token=cur, grant_type="refresh_token")
    new = res.get("refresh_token")
    if new and new != cur:
        save_refresh(new)
    return res["access_token"]
