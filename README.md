# dpa-salesforce-upload

入金後に、Salesforce へ取引先責任者（Contact）と商談を登録するスクリプトです。

| ファイル | 役割 |
|---|---|
| `upload.py` | `upload.csv` から、取引先責任者を Upsert（外部ID: `EntryNumber__c`）し、Flow/Trigger が作った商談を更新します（無ければ作成） |
| `save_release.py` | ポータル以外（振込など）で決済済みの会員について、`tempid.csv` の DPA ID から一時保存（`TemporaryStorage__c`）を探し、Contact に反映して、一時保存を解除します |
| `upload.sample.csv` / `tempid.sample.csv` | CSVの見出し（ヘッダー）の見本。データは入っていません |

## 絶対に守ること

- **パスワードなどの認証情報を、コードに書かない。** `.env` に書きます。`.env` は GitHub に上げません。
- **申込者の情報が入った CSV、ログ、バックアップを、GitHub に上げない。**（`.gitignore` で除外していますが、`git add` の前に `git status` で確認してください）

## 新しいパソコンで使い始める

1. Python 3.10 以上と Git をインストールします。
2. PowerShell で、次を実行します。

   ```
   git clone <このリポジトリのURL>
   cd dpa-salesforce-upload
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   copy .env.example .env
   ```

3. `.env` をメモ帳で開き、接続情報を入れます（パスワード管理ツールなどで控えておくと便利です）。
4. CSV（`upload.csv`）を、このフォルダに置いて、実行します。

   ```
   python upload.py
   ```

   結果は `logs/` フォルダに残ります。

## 先に、テスト環境（Sandbox）で試す

`.env` の `SF_DOMAIN=test` にして、Sandbox のユーザー名・パスワードを入れれば、本番に影響せずに、試せます。

## Salesforce への接続方法（`sf_auth.py`）

`.env` の内容で、自動的に切り替わります。

| `.env` の状態 | 接続方法 |
|---|---|
| `SF_CONSUMER_KEY` がある | **OAuth（クライアント資格情報フロー）**。`SF_CONSUMER_SECRET` と `SF_MY_DOMAIN` も必要 |
| `SF_CONSUMER_KEY` がない | ユーザー名とパスワード（`SF_USERNAME` / `SF_PASSWORD`）。従来の方法 |

- ユーザー名とパスワードでのログイン（SOAP API の `login()`）は、Salesforce が **Summer '27 リリースで廃止する**と案内しています。OAuth への移行が必要です。
- OAuth の準備（Salesforce の管理者）: 設定 → 外部クライアントアプリ マネージャー → 新規。OAuth を有効にして、スコープに `api` を選び、「クライアント資格情報フロー」を有効にします。**ポリシー（Policies）タブでも**、同じフローを有効にして、実行ユーザー（Run As）を指定します。設定の「Consumer Key and Secret」から、キーとシークレットを控えて、`.env` に入れます。
- **シークレットは、パスワードと同じ扱い**です。`.env` にだけ書き、GitHub やチャットには貼りません。
