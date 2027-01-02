#!/usr/bin/env python3
"""アプリから受け取ったワークアウトを Strava に反映する。

append : 同じ時間帯のジム記録（Garmin など）の説明欄に種目・重量を書き足す
create : 構造化セット付きの新しいアクティビティとして投稿する
入力は GITHUB_EVENT_PATH から読む（ワークアウトの中身をログに出さないため）。
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

import strava_token

API = "https://www.strava.com/api/v3"
GYM = {"WeightTraining", "Workout", "Crossfit", "HighIntensityIntervalTraining"}
HEAD, FOOT = "【筋トレ記録】", "（トレーニングログより）"
WAIT_MIN = int(os.environ.get("WAIT_MIN", "15"))


def call(token, method, path, params=None, body=None, ctype=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    h = {"Authorization": "Bearer " + token}
    if ctype:
        h["Content-Type"] = ctype
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h, method=method), timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            sys.exit("Strava への書き込みが許可されていません。アプリの設定から許可し直してください")
        sys.exit("Strava との通信に失敗しました（%s %s: HTTP %s）" % (method, path.split("/")[1], e.code))


def iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def find(token, p):
    """重なりが一番大きいジム記録を返す。開始時刻が無い記録は、その日に1件だけのときに限る。"""
    tz = timezone(timedelta(seconds=p["offset"]))
    day = datetime.fromisoformat(p["date"]).replace(tzinfo=tz)
    acts = call(token, "GET", "/athlete/activities", {
        "after": int((day - timedelta(hours=6)).timestamp()),
        "before": int((day + timedelta(hours=36)).timestamp()), "per_page": 100})
    acts = [a for a in acts if (a.get("sport_type") or a.get("type")) in GYM]
    if not p["start"]:
        same = [a for a in acts if a["start_date_local"][:10] == p["date"]]
        return same[0] if len(same) == 1 else None
    s = iso(p["start"]) - timedelta(minutes=10)
    e = iso(p["start"]) + timedelta(minutes=(p["min"] or 60) + 10)
    best, score = None, 0
    for a in acts:
        b = iso(a["start_date"])
        ov = (min(e, b + timedelta(seconds=a["elapsed_time"])) - max(s, b)).total_seconds()
        if ov > score:
            best, score = a, ov
    return best


def append(token, act, text):
    old = call(token, "GET", "/activities/%s" % act["id"]).get("description") or ""
    block = HEAD + "\n" + text + "\n" + FOOT
    i = old.find(HEAD)
    if i >= 0:
        j = old.find(FOOT, i)
        new = old[:i] + block + (old[j + len(FOOT):] if j >= 0 else "")
    else:
        new = (old.rstrip() + "\n\n" + block) if old.strip() else block
    if new == old:
        print("変更はありません")
        return
    call(token, "PUT", "/activities/%s" % act["id"],
         body=json.dumps({"description": new}).encode(), ctype="application/json")
    print("既存のアクティビティに書き足しました")


def create(token, p):
    if not p["start"]:
        sys.exit("開始時刻の記録がないため、新しく投稿できません")
    start = iso(p["start"]).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {"version": "1.0", "start_time": start, "utc_offset": int(p["offset"]),
           "elapsed_time": max(60, int((p["min"] or 1) * 60)), "creator": {"name": "Training Log"}, "sets": p["sets"]}
    b = uuid.uuid4().hex
    fields = {"data_type": "json", "sport_type": "WeightTraining", "name": p["title"],
              "description": HEAD + "\n" + p["text"] + "\n" + FOOT, "trainer": "1",
              "external_id": "workoutlog-" + start}
    body = "".join('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v) for k, v in fields.items())
    body += ('--%s\r\nContent-Disposition: form-data; name="file"; filename="workout.json"\r\n'
             'Content-Type: application/json\r\n\r\n%s\r\n--%s--\r\n') % (b, json.dumps(doc), b)
    up = call(token, "POST", "/uploads", body=body.encode(), ctype="multipart/form-data; boundary=" + b)
    for _ in range(30):
        if up.get("error"):
            sys.exit("Strava が投稿を受け付けませんでした: " + str(up["error"])[:200])
        if up.get("activity_id"):
            print("新しいアクティビティを投稿しました")
            return
        time.sleep(3)
        up = call(token, "GET", "/uploads/%s" % (up.get("id_str") or up["id"]))
    sys.exit("Strava の処理が終わりませんでした。Strava 側で投稿の有無を確認してください")


def main():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        inp = json.load(f)["inputs"]
    if inp["kind"] == "auth":
        strava_token.authorize(inp["payload"].strip())
        print("Strava の許可を登録しました")
        return
    p = json.loads(inp["payload"])
    if p.get("v") != 1 or p.get("mode") not in ("append", "create") or not p.get("sets"):
        sys.exit("データの形式が違います")
    datetime.fromisoformat(p["date"])
    token = strava_token.get_token()
    act = find(token, p)
    if p["mode"] == "append":
        for _ in range(WAIT_MIN):
            if act:
                break
            print("Garmin の記録を待っています", flush=True)
            time.sleep(60)
            act = find(token, p)
        if not act:
            sys.exit("同じ時間帯のジム記録が Strava に見つかりませんでした")
    if act:  # create でも既存の記録があれば二重にせず書き足す
        append(token, act, p["text"])
    else:
        create(token, p)


if __name__ == "__main__":
    main()
