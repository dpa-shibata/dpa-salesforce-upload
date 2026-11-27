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

## 今後の注意：Salesforce の認証方式

このスクリプトは、ユーザー名とパスワードで、Salesforce にログインしています（SOAP API の `login()`）。Salesforce は、この方式を、**Summer '27 リリースで廃止する**と案内しています。OAuth（External Client App）への移行が必要になります。自動実行（クラウドでの定期実行）を作るときに、あわせて、移行します。
