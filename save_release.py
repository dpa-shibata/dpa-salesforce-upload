#!/usr/bin/env python3
"""
Salesforce 一時保存 → Contact 反映＆解除スクリプト

【対象】
  ポータル以外の方法（振込など）で決済が完了しているが、
  ポータル上の一時保存解除が行われていない会員。

【処理内容】
  0. tempid.csv の C列（技能会員番号 = DpaId__c）を読み込み
     → TemporaryStorage__c を DPA ID で自動検索して TEMP_STORAGE_ID を特定
  1. TemporaryStorage__c レコードの全データを取得
  2. データをCSVに保存（バックアップ）
  3. TemporaryStorage__c → Contact にフィールドを反映（更新）
  4. ContactId__c をクリア
  5. TemporaryStorage__c レコードを削除（一時保存を解除）

【写真について】
  写真はポータルで会員が決済する瞬間にブラウザ経由で取得されGoogleドライブに保存されます。
  本スクリプトの対象者はその処理が実行されていないため、写真はGoogleドライブ未保存です。
  写真のGoogleドライブへのアップロードは別途手動で対応してください。

【CSV仕様】
  - tempid.csv は upload.csv と全く同じ項目（列構成）のCSVを使用します。
  - 1行目: ヘッダー
  - C列（3列目）: 技能会員番号（DPA ID）例: 0103_001_00001
  - 複数行ある場合はすべて処理します
"""

import csv
import os
import sys
from datetime import datetime
from pathlib import Path

from simple_salesforce import Salesforce

try:
    from dotenv import load_dotenv  # pip install python-dotenv（任意。入っていれば .env を読み込む）
    load_dotenv()
except ImportError:
    pass

def _require_env(name: str) -> str:
    """必須の環境変数を読む。未設定なら、わかりやすいメッセージで止める。"""
    value = os.environ.get(name)
    if not value:
        sys.exit(f"環境変数 {name} が設定されていません。.env ファイルを確認してください（.env.example を参考にします）。")
    return value


# ============================================================
# ★ 接続設定
# ============================================================
# ※ 認証情報は、コードに書かず、環境変数（.env ファイル）から読み込みます
SF_USERNAME       = _require_env("SF_USERNAME")
SF_PASSWORD       = _require_env("SF_PASSWORD")
SF_SECURITY_TOKEN = os.environ.get("SF_SECURITY_TOKEN", "")   # MFA有効環境では空欄でOK
SF_DOMAIN         = os.environ.get("SF_DOMAIN", "login")      # 本番: login / Sandbox: test

# ============================================================
# ★ CSVファイルパス（tempid.csv のパスを指定）
#    ※ upload.csv とは別ファイル。列構成（ヘッダー・C列=DPA ID）は
#       upload.csv と同じ形式で用意してください。
# ============================================================
CSV_FILE = "tempid.csv"

# ============================================================
# 保存先フォルダ（ログ・バックアップCSV）
# ============================================================
SAVE_DIR = "logs"

# ============================================================
# TemporaryStorage__c → Contact フィールドマッピング
# ============================================================
TEMP_TO_CONTACT_MAP = {
    # 氏名
    "Sei__c"            : "LastName",
    "Mei__c"            : "FirstName",
    # フリガナ
    "SeiKatakana__c"    : "KanaSei__c",
    "MeiKatakana__c"    : "KanaMei__c",
    # メール
    "StorageEmail__c"   : "Email",
    # 電話番号
    "Denwabango__c"     : "MobilePhone",
    # 住所
    "Yuubinbangou__c"   : "MailingPostalCode",
    "Todouhuken__c"     : "MailingState",
    "Sikugun__c"        : "MailingCity",
    "Tyousonmei__c"     : "MailingStreet",
    "Birumei__c"        : "MailingBuilding__c",
    # 別郵送先住所
    "Yuubinbangou_other__c"  : "MailingPostalCode2__c",
    "Todouhuken_other__c"    : "MailingState2__c",
    "Sikugun_other__c"       : "MailingCity2__c",
    "Tyousonmei_other__c"    : "MailingStreet2__c",
    "Birumei_other__c"       : "MailingBuilding2__c",
    # 所有資格（Shoyushikaku__c はDPA IDで条件分岐するため別処理）
    # 性別（一時保存: Seibetu__c → Contact: Seibetsu__c ※スペルが異なる）
    "Seibetu__c"        : "Seibetsu__c",
    # 保険種別
    "HokenShubetsu__c"  : "HokenShubetsu__c",
    # 法人住所
    "Houzinzyusho__c"   : "HojinJusyo__c",
    # 期限日（読み取り専用のため更新不可 → マッピングから除外）
    # "Kigenbi__c"      : "Kigenbi__c",
    # "Kigenbi_inst__c" : "Kigenbi_inst__c",
    # DPA ID
    "DpaId__c"          : "DpaId__c",
    # 写真フィールドは base64 → ファイル保存の特殊処理があるため
    # ここには含めず、STEP 3 内の写真処理ブロックで個別にセットします。
    # "LocalPassLisensePicture__c" : "LisensePicture__c",  # → STEP 3 写真処理で対応
    # "LocalPassStatusPicture__c"  : "StatusPicture__c",   # → STEP 3 写真処理で対応
    # 問い（Toi3__c は TemporaryStorage__c に存在しないため除外）
    "Toi1__c"           : "Toi1__c",
    "Toi2__c"           : "Toi2__c",
}

# ============================================================
# 接続
# ============================================================
print("Salesforceに接続中...")
sf = Salesforce(
    username=SF_USERNAME,
    password=SF_PASSWORD,
    security_token=SF_SECURITY_TOKEN,
    domain=SF_DOMAIN,
)
print(f"接続成功: {sf.sf_instance}\n")

# ============================================================
# STEP 0: CSVからDPA IDを読み込み → TEMP_STORAGE_ID を検索
# ============================================================
print("=" * 60)
print("【STEP 0】CSVからDPA IDを読み込み → TemporaryStorage__c を検索")
print("=" * 60)

# CSVを読み込み
csv_path = Path(CSV_FILE)
if not csv_path.exists():
    print(f"  → エラー: CSVファイルが見つかりません: {CSV_FILE}")
    exit(1)

dpa_id_list = []
with open(csv_path, encoding="utf-8-sig", newline="") as f:
    reader = csv.reader(f)
    header = next(reader)  # 1行目はヘッダー
    print(f"  ヘッダー: {header}")
    for row_num, row in enumerate(reader, start=2):
        if len(row) < 3:
            print(f"  [警告] 行{row_num}: C列が存在しません。スキップします。")
            continue
        dpa_id = row[2].strip()  # C列（0始まりでindex=2）
        if not dpa_id:
            print(f"  [警告] 行{row_num}: DPA IDが空欄です。スキップします。")
            continue
        dpa_id_list.append(dpa_id)
        print(f"  行{row_num}: DPA ID = {dpa_id}")

if not dpa_id_list:
    print("  → 処理対象のDPA IDがありません。CSVを確認してください。")
    exit(1)

print(f"\n  処理対象: {len(dpa_id_list)} 件")

# DPA IDごとにTemporaryStorage__cを検索
tasks     = []  # [(dpa_id, temp_storage_id, name), ...]
skip_list = []  # [(dpa_id, reason), ...]

for dpa_id in dpa_id_list:
    result = sf.query(
        f"SELECT Id, Sei__c, Mei__c, ContactId__c FROM TemporaryStorage__c "
        f"WHERE DpaId__c = '{dpa_id}' AND ContactId__c != null "
        f"ORDER BY LastModifiedDate DESC LIMIT 5"
    )
    if result['totalSize'] == 0:
        reason = "TemporaryStorage__c が見つかりません（または ContactId__c 未設定）"
        print(f"  [スキップ] DPA ID={dpa_id} → {reason}")
        skip_list.append((dpa_id, reason))
        continue
    if result['totalSize'] > 1:
        print(f"  [警告] DPA ID={dpa_id} → {result['totalSize']} 件見つかりました。最新のレコードを使用します。")
    rec = result['records'][0]
    ts_id = rec['Id']
    name  = f"{rec.get('Sei__c', '')} {rec.get('Mei__c', '')}"
    print(f"  ✓ DPA ID={dpa_id} → TemporaryStorage ID={ts_id}  氏名={name}")
    tasks.append((dpa_id, ts_id, name))

if not tasks:
    print("\n  → 処理対象レコードが見つかりませんでした。終了します。")
    exit(0)

print(f"\n  実行対象: {len(tasks)} 件")

# ============================================================
# TemporaryStorage__c フィールド一覧を取得（一度だけ）
# ============================================================
obj_describe = sf.TemporaryStorage__c.describe()
all_fields = [f['name'] for f in obj_describe['fields']]

# ============================================================
# 各レコードを処理
# ============================================================
Path(SAVE_DIR).mkdir(parents=True, exist_ok=True)
success_count = 0
error_count   = 0
result_list   = []  # [(dpa_id, name, status, note), ...]

for task_num, (dpa_id, TEMP_STORAGE_ID, name) in enumerate(tasks, start=1):
    print()
    print("*" * 60)
    print(f"【処理 {task_num}/{len(tasks)}】DPA ID={dpa_id}  TemporaryStorage ID={TEMP_STORAGE_ID}")
    print("*" * 60)

    # ----------------------------------------------------------
    # STEP 1: 一時保存レコードの全データを取得
    # ----------------------------------------------------------
    print()
    print(f"  【STEP 1】一時保存レコードを取得")

    record_data = {}
    for i in range(0, len(all_fields), 20):
        chunk = all_fields[i:i + 20]
        soql = (
            f"SELECT {', '.join(chunk)} FROM TemporaryStorage__c "
            f"WHERE Id = '{TEMP_STORAGE_ID}' LIMIT 1"
        )
        try:
            result = sf.query(soql)
            if result['totalSize'] > 0:
                for k, v in result['records'][0].items():
                    if k != 'attributes':
                        record_data[k] = v
        except Exception as e:
            print(f"    [警告] フィールド取得エラー（スキップ）: {e}")

    if not record_data:
        print(f"  → レコードが見つかりませんでした。スキップします。")
        error_count += 1
        result_list.append((dpa_id, name, "✗ エラー", "一時保存レコード取得失敗"))
        continue

    contact_id = record_data.get("ContactId__c")
    print(f"    → データ取得完了")
    print(f"    → 紐付きContact ID: {contact_id}")

    if not contact_id:
        print(f"    → ContactId__c が未設定のため、Contactへの反映をスキップします。")

    # ----------------------------------------------------------
    # STEP 2: CSVにバックアップ保存
    # ----------------------------------------------------------
    print()
    print(f"  【STEP 2】CSVにバックアップ保存")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_backup = Path(SAVE_DIR) / f"draft_backup_{dpa_id}_{timestamp}.csv"

    with open(csv_backup, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["フィールドAPI名", "値"])
        for k, v in sorted(record_data.items()):
            writer.writerow([k, v if v is not None else ""])

    print(f"    → 保存完了: {csv_backup}")

    # ----------------------------------------------------------
    # STEP 3: Contact にデータを反映
    # ----------------------------------------------------------
    print()
    print(f"  【STEP 3】Contactにデータを反映")

    if contact_id:
        contact_body = {}

        for temp_field, contact_field in TEMP_TO_CONTACT_MAP.items():
            value = record_data.get(temp_field)
            if value is not None and value != "" and value is not False:
                contact_body[contact_field] = value

        # 電話番号を Phone にもセット（Denwabango__c → MobilePhone と同じ値）
        tel = record_data.get("Denwabango__c")
        if tel:
            contact_body["Phone"] = tel
            print(f"    電話番号をセット: Phone = {tel}")

        # 所有資格（DPA IDプレフィックスで条件分岐）
        ts_dpa_id  = record_data.get("DpaId__c", "")
        dpa_prefix = ts_dpa_id[:4] if len(ts_dpa_id) >= 4 else ts_dpa_id

        if dpa_prefix in ("0101", "0102", "0103", "0104"):  # 新区分（Script登録）
            # Shoyushikaku_3kyu__c：0101～0104は全員「エキスパート相当の3級資格」を保有
            contact_body["Shoyushikaku_3kyu__c"] = "ドローン操縦士回転翼スペシャリスト"

            # Shoyushikaku__c：メイン資格（0103のみインストラクター、他はエキスパート）
            if dpa_prefix == "0103":
                contact_body["Shoyushikaku__c"] = "ドローン操縦士インストラクター"
                print(f"    DPA IDプレフィックス={dpa_prefix} → インストラクター区分（新区分）")
            else:
                contact_body["Shoyushikaku__c"] = "ドローン操縦士エキスパート"
                print(f"    DPA IDプレフィックス={dpa_prefix} → エキスパート区分（新区分）")
        else:
            # 0000～0099：旧区分。手動アップロードで既にShoyushikaku__cが
            # 設定済みのため、ここでは変更しない（現状の値を維持）。
            print(f"    DPA IDプレフィックス={dpa_prefix} → 旧区分（0000-0099）のため、"
                  f"Shoyushikaku__c は変更せず現状を維持します。")

        # 生年月日（Nen__c + Tuki__c + Niti__c → Birthdate / YYYY-MM-DD形式）
        nen  = (record_data.get("Nen__c")  or "").strip()
        tuki = (record_data.get("Tuki__c") or "").strip().zfill(2)
        niti = (record_data.get("Niti__c") or "").strip().zfill(2)
        if nen and tuki and niti:
            contact_body["Birthdate"] = f"{nen}-{tuki}-{niti}"
            print(f"    生年月日をセット: {nen}-{tuki}-{niti}")
        else:
            print(f"    生年月日: Nen__c={nen!r} / Tuki__c={tuki!r} / Niti__c={niti!r}"
                  f" → いずれかが空欄のためスキップ")

        # ----------------------------------------------------------
        # 写真処理（スキップ）
        #
        # 本スクリプトの対象者は「決済が別の方法で完了済みのため、ポータル上の
        # 一時保存解除が実行されなかった会員」です。
        #
        # ポータルは会員がオンラインで決済する瞬間に、ブラウザ経由で会員の
        # ローカルPCから写真を取得してGoogleドライブに保存します。
        # そのため、ポータルを経由しなかった今回の対象者の写真は
        # Googleドライブへの保存がされていません。
        #
        # このスクリプトはスタッフのPCで動作するため、会員のPCにある写真には
        # アクセスできません。写真はGoogleドライブへの別途手動アップロードが必要です。
        # ----------------------------------------------------------
        print()
        print(f"    【写真処理】スキップ")
        print(f"      ※ 写真は会員がポータルで決済する際に取得されます。")
        print(f"      ※ 今回の対象者は別途Googleドライブへの手動アップロードが必要です。")
        for temp_field, label in [
            ("LocalPassLisensePicture__c", "ライセンスカード写真"),
            ("LocalPassStatusPicture__c",  "身分証写真"),
        ]:
            raw = record_data.get(temp_field)
            if raw:
                print(f"      {label}: Salesforceのファイル名 = {raw!r} → 手動対応が必要")

        if contact_body:
            print(f"    反映するフィールド:")
            for k, v in contact_body.items():
                print(f"      {k:40s} = {v}")

            # まず一括で試みる
            try:
                sf.Contact.update(contact_id, contact_body)
                print(f"\n    → Contact更新成功 (ID: {contact_id})")
            except Exception as e:
                # 失敗したら1件ずつ試みてエラー詳細を表示
                print(f"\n    → 一括更新エラー: {e}")
                print("    → フィールドを1件ずつ反映します...")
                ok_fields = []
                ng_fields = []
                for k, v in contact_body.items():
                    try:
                        sf.Contact.update(contact_id, {k: v})
                        ok_fields.append(k)
                        print(f"      ✓ {k} = {v}")
                    except Exception as e2:
                        ng_fields.append((k, v, str(e2)))
                        print(f"      ✗ {k} = {v}")
                print(f"\n    → 成功: {len(ok_fields)} 件 / 失敗: {len(ng_fields)} 件")
                if ng_fields:
                    print()
                    print("    ★ 失敗フィールド一覧:")
                    for k, v, err in ng_fields:
                        if "No such column" in err:
                            reason = f"Contactにフィールド '{k}' が存在しません"
                        elif "INVALID_FIELD" in err:
                            reason = "フィールド名が不正です"
                        elif "READ_ONLY" in err or "not updatable" in err.lower():
                            reason = "読み取り専用フィールドです"
                        else:
                            reason = err[:100]
                        print(f"      {k:40s} → {reason}")
        else:
            print("    → 反映するデータがありません。")
    else:
        print("    → ContactId__c が未設定のためスキップしました。")

    # ----------------------------------------------------------
    # STEP 3.5: syutokubi_3kyu__c と同じ日付を各フィールドにセット
    # ----------------------------------------------------------
    print()
    print(f"  【STEP 3.5】技能認証開始日・保険開始日をセット")

    if contact_id:
        try:
            result = sf.query(
                f"SELECT syutokubi_3kyu__c FROM Contact WHERE Id = '{contact_id}' LIMIT 1"
            )
            if result['totalSize'] > 0:
                syutokubi = result['records'][0].get('syutokubi_3kyu__c')
                if syutokubi:
                    sf.Contact.update(contact_id, {
                        "GinoNinshoKaishi__c"         : syutokubi,
                        "SaishuHokenKaishibi__c"      : syutokubi,
                        "syutokubi_INST__c"           : syutokubi,
                        "FirstApplicationFlag3kyuu__c": True,
                        "FirstApplicationFlagMI__c"   : True,
                        "FirstApplicationFlagINST__c" : True,
                    })
                    print(f"    → セット成功: {syutokubi}")
                    print(f"       GinoNinshoKaishi__c / SaishuHokenKaishibi__c = {syutokubi}")
                    print(f"       syutokubi_INST__c = {syutokubi}")
                    print(f"       FirstApplicationFlag 3kyuu/MI/INST = True")
                else:
                    print("    → syutokubi_3kyu__c が空のためスキップしました。")
            else:
                print("    → Contactが見つかりませんでした。")
        except Exception as e:
            print(f"    → エラー: {e}")
    else:
        print("    → ContactId__c が未設定のためスキップしました。")

    # ----------------------------------------------------------
    # STEP 4: ContactId__c をクリア → 一時保存を削除
    # ----------------------------------------------------------
    print()
    print(f"  【STEP 4】一時保存を解除（削除）")

    try:
        sf.TemporaryStorage__c.update(TEMP_STORAGE_ID, {"ContactId__c": None})
        print("    → ContactId__c クリア成功")
    except Exception as e:
        print(f"    → ContactId__c クリア失敗（そのまま削除を試みます）: {e}")

    try:
        sf.TemporaryStorage__c.delete(TEMP_STORAGE_ID)
        print("    → 一時保存レコード削除成功")
    except Exception as e:
        print(f"    → 削除失敗: {e}")

    # ----------------------------------------------------------
    # STEP 5: 削除確認
    # ----------------------------------------------------------
    print()
    print(f"  【STEP 5】一時保存の解除を確認")

    verify = sf.query(
        f"SELECT Id FROM TemporaryStorage__c WHERE Id = '{TEMP_STORAGE_ID}' LIMIT 1"
    )
    if verify['totalSize'] == 0:
        print("    → 確認OK：一時保存レコードは正常に削除されました（解除完了）")
        success_count += 1
        result_list.append((dpa_id, name, "✓ 成功", ""))
    else:
        print("    → ★ 警告：一時保存レコードがまだ残っています。削除に失敗した可能性があります。")
        print(f"       レコードID: {TEMP_STORAGE_ID}")
        error_count += 1
        result_list.append((dpa_id, name, "✗ エラー", "一時保存レコード削除未完了"))

# ============================================================
# 最終サマリ
# ============================================================
print()
print("=" * 60)
print("【最終サマリ】")
print(f"  CSV読み込み : {len(dpa_id_list)} 件")
print(f"  処理実行    : {len(tasks)} 件（TemporaryStorage検出）")
print(f"  成功        : {success_count} 件")
print(f"  エラー      : {error_count} 件")
print(f"  スキップ    : {len(skip_list)} 件（TemporaryStorage未検出）")
print(f"  ログ保存先  : {SAVE_DIR}/")
print()
print("  【行別結果一覧】")
for dpa_id, reason in skip_list:
    print(f"    - スキップ  {dpa_id}  ({reason})")
for dpa_id, nm, status, note in result_list:
    note_str = f"  ({note})" if note else ""
    print(f"    {status}  {dpa_id}  {nm}{note_str}")
print("=" * 60)
print("処理完了")
print("=" * 60)