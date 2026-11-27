"""Salesforce への接続（OAuth／ユーザー名＋パスワードの切り替え）

.env に SF_CONSUMER_KEY があれば、OAuth（クライアント資格情報フロー）で接続します。
なければ、従来どおり、ユーザー名とパスワードで接続します。
（ユーザー名とパスワードでのログインは、Salesforce が Summer '27 で廃止予定です）
"""
import os
import sys

import requests
from simple_salesforce import Salesforce

try:
    from dotenv import load_dotenv  # pip install python-dotenv（任意）
    load_dotenv()
except ImportError:
    pass


def _require(name: str) -> str:
    """必須の環境変数を読む。未設定なら、わかりやすいメッセージで止める。"""
    value = os.environ.get(name)
    if not value:
        sys.exit(f"環境変数 {name} が設定されていません。.env ファイルを確認してください（.env.example を参考にします）。")
    return value


def _connect_oauth(consumer_key: str) -> Salesforce:
    consumer_secret = _require("SF_CONSUMER_SECRET")
    # 例: xxxxx.my.salesforce.com（先頭の https:// は、あってもなくても構いません）
    host = _require("SF_MY_DOMAIN").replace("https://", "").replace("http://", "").strip("/")
    resp = requests.post(
        f"https://{host}/services/oauth2/token",
        data={
            "grant_type": "client_credentials",
            "client_id": consumer_key,
            "client_secret": consumer_secret,
        },
        timeout=30,
    )
    if resp.status_code != 200:
        # エラーの種類と説明だけを表示する（キーやシークレットは表示しない）
        try:
            body = resp.json()
            detail = f"{body.get('error', '')}: {body.get('error_description', '')}"
        except ValueError:
            detail = "(応答を読み取れませんでした)"
        sys.exit(f"OAuth 接続に失敗しました（HTTP {resp.status_code}）: {detail}")
    body = resp.json()
    return Salesforce(instance_url=body["instance_url"], session_id=body["access_token"])


def _connect_password() -> Salesforce:
    return Salesforce(
        username=_require("SF_USERNAME"),
        password=_require("SF_PASSWORD"),
        security_token=os.environ.get("SF_SECURITY_TOKEN", ""),   # MFA有効環境では空欄でOK
        domain=os.environ.get("SF_DOMAIN", "login"),               # 本番: login / Sandbox: test
    )


def connect() -> Salesforce:
    """環境変数に応じて、OAuth または、ユーザー名＋パスワードで接続する。"""
    consumer_key = os.environ.get("SF_CONSUMER_KEY")
    if consumer_key:
        return _connect_oauth(consumer_key)
    return _connect_password()
