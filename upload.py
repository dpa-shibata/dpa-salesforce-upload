#!/usr/bin/env python3
"""
Salesforce DataLoader Upsert 自動化スクリプト
手順書「【初回】データローダ手順書_20250602.xlsx」に基づく

対象オブジェクト : 取引先責任者 (Contact)
Upsert 外部ID    : EntryNumber__c
バッチサイズ     : 1件ずつ処理（手順書の設定に準拠）
対応CSV          : upload.csv

【事前準備】
  pip install simple-salesforce

【注意】
  接続情報は、環境変数（.env ファイル）に設定してから実行してください（README.md を参照）。
"""

import csv
import os
import logging
import re
import sys
import time
from datetime import datetime, timedelta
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
# ★ 設定項目（実行前に必ずご確認ください）
# ============================================================

# --- Salesforce 接続設定 ------------------------------------
# ※ 認証情報は、コードに書かず、環境変数（.env ファイル）から読み込みます
SF_USERNAME       = _require_env("SF_USERNAME")
SF_PASSWORD       = _require_env("SF_PASSWORD")
SF_SECURITY_TOKEN = os.environ.get("SF_SECURITY_TOKEN", "")   # MFA有効環境では空欄でOK
SF_DOMAIN         = os.environ.get("SF_DOMAIN", "login")      # 本番: login / Sandbox: test

# --- ファイル設定 --------------------------------------------
CSV_FILE_PATH  = "upload.csv"   # ← CSVのファイル名
RESULT_LOG_DIR = "logs"         # ← ログ保存フォルダ

# --- Upsert 設定 --------------------------------------------
SALESFORCE_OBJECT = "Contact"         # 取引先責任者
EXTERNAL_ID_FIELD = "EntryNumber__c"  # 外部ID

# --- メールアドレス列設定 ------------------------------------
# CSVのW列（メールアドレス）のヘッダー名を指定してください
CSV_EMAIL_COLUMN = "メールアドレス"   # ← CSVのW列のヘッダー名

# --- 取引先名マッピング（DPA IDの先頭4桁 → Salesforce取引先名）----
# DPA IDの先頭4桁に対応する取引先名を設定してください
DPA_ID_ACCOUNT_MAP = {
    "0101": "国家資格一等",
    "0102": "国家資格二等",
    "0103": "FDAインストラクター",
    "0104": "FDA操縦士",
}

# --- 商談設定 -----------------------------------------------
# Flow/Triggerが自動作成した商談を検索・更新します
# 商談が見つからなかった場合のフォールバック用設定
OPPORTUNITY_ACCOUNT_NAME = "一般社団法人ドローン操縦士協会"  # 固定の取引先名
OPPORTUNITY_TYPE         = "技能認定業(ライセンス認定業)"     # 種別
OPPORTUNITY_STAGE        = "案件：成立"                       # フェーズ
OPPORTUNITY_CLOSE_DAYS   = 30                                 # 申請日からの日数

# Flow/Triggerが商談を作成するまでの待機秒数（調整可能）
FLOW_WAIT_SECONDS = 5

# --- CSVフィールド → Salesforce フィールド マッピング ------
FIELD_MAPPING = {
    # ---- 標準・外部ID項目 ----
    "エントリーNo."          : "EntryNumber__c",
    "取引先責任者：取引先ID"  : "DpaId__c",           # 技能認定番号（CSV C列の値をそのままセット）
    "姓"                     : "LastName",
    "名"                     : "FirstName",

    # ---- カスタム項目 ----
    "申請日"                                  : "PhotoRegistrationNoticeDay__c",
    "フリガナ（姓）"                          : "KanaSei__c",
    "フリガナ（名）"                          : "KanaMei__c",
    "コース名"                                : "CourseMei__c",
    "講習開始日(3級)"                         : "Kousyuukaishibi_3kyu__c",
    "座学修了日(3級)"                         : "zagakusyuuryou_3kyu__c",
    "実地修了日(3級)"                         : "jittisyuuryou_3kyu__c",
    # "所有資格(3級)" は固定値「ドローン操縦士回転翼スペシャリスト」をセット（FIELD_MAPPINGから除外）
    "基本飛行"                                : "KihonHiko__c",
    "夜間飛行"                                : "YakanHiko__c",
    "目視外飛行"                              : "MokushigaiHiko__c",
    "高高度飛行"                              : "KokodoHiko__c",
    "物件投下"                                : "BukkenToka__c",
    "危険物輸送"                              : "KikenbutsuYuso__c",
    "合計飛行時間(実機)(3級)"                 : "goukeihikoujikan_3kyu__c",
    "合計飛行時間(シミュレーター)(3級)"       : "goukeihikoujikan_sim_3kyu__c",
    "合格通知"                                : "PassingNotice__c",
    "オーダーID"                             : "OrderID__c",
}

# ============================================================
# ログ設定
# ============================================================

def setup_logger(log_dir: str) -> logging.Logger:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file  = Path(log_dir) / f"upsert_{timestamp}.log"

    logger = logging.getLogger("sf_upsert")
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s",
                            datefmt="%Y-%m-%d %H:%M:%S")

    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    logger.info(f"ログファイル: {log_file}")
    return logger


# ============================================================
# Salesforce 接続
# ============================================================

def connect_salesforce(logger: logging.Logger) -> Salesforce:
    logger.info("Salesforce に接続中...")
    try:
        sf = Salesforce(
            username=SF_USERNAME,
            password=SF_PASSWORD,
            security_token=SF_SECURITY_TOKEN,
            domain=SF_DOMAIN,
        )
        logger.info(f"接続成功（インスタンス: {sf.sf_instance}）")
        return sf
    except Exception as e:
        logger.error(f"接続失敗: {e}")
        sys.exit(1)


# ============================================================
# CSV 読み込み
# ============================================================

def load_csv(csv_path: str, logger: logging.Logger) -> list[dict]:
    path = Path(csv_path)
    if not path.exists():
        logger.error(f"CSVファイルが見つかりません: {csv_path}")
        sys.exit(1)
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        records = list(reader)
        headers = reader.fieldnames or []
    logger.info(f"CSVを読み込みました: {len(records)} 件（ファイル: {csv_path}）")
    logger.info(f"CSVヘッダー一覧: {headers}")

    # FIELD_MAPPINGと一致しないヘッダーを警告
    for csv_col in FIELD_MAPPING:
        if csv_col not in headers:
            logger.warning(f"  [未一致] FIELD_MAPPINGのキー '{csv_col}' がCSVヘッダーに見つかりません")
    if CSV_EMAIL_COLUMN not in headers:
        logger.warning(f"  [未一致] メールアドレス列 '{CSV_EMAIL_COLUMN}' がCSVヘッダーに見つかりません")

    return records


# ============================================================
# ユーティリティ
# ============================================================

def convert_date(value: str) -> str:
    """YYYY/M/D や YYYY-M-D を YYYY-MM-DD に変換する。"""
    if re.match(r'^\d{4}[/\-]\d{1,2}[/\-]\d{1,2}$', value):
        sep   = '/' if '/' in value else '-'
        parts = value.split(sep)
        try:
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
            return f"{y:04d}-{m:02d}-{d:02d}"
        except (ValueError, IndexError):
            pass
    return value


def map_record(row: dict, logger: logging.Logger) -> dict | None:
    """
    CSVの1行を FIELD_MAPPING に従って Salesforce 用データに変換する。
    外部IDが空の行はスキップ（None を返す）。
    日付形式の値は自動変換。
    """
    sf_record = {}
    for csv_col, sf_field in FIELD_MAPPING.items():
        value = row.get(csv_col, "").strip()

        # 外部IDが空ならスキップ
        if sf_field == EXTERNAL_ID_FIELD and not value:
            logger.warning(f"外部ID（{csv_col}）が空のためスキップ")
            return None

        if value:
            value = convert_date(value)
            sf_record[sf_field] = value

    # マッピングされたフィールドをログに出力（空欄チェック用）
    mapped = {k: v for k, v in sf_record.items() if k != EXTERNAL_ID_FIELD}
    empty_fields = [
        csv_col for csv_col, sf_field in FIELD_MAPPING.items()
        if sf_field != EXTERNAL_ID_FIELD and not row.get(csv_col, "").strip()
    ]
    logger.info(f"  マッピング済み項目: {list(mapped.keys())}")
    if empty_fields:
        logger.info(f"  CSV空欄のため未セット: {empty_fields}")

    return sf_record


# ============================================================
# Contact情報取得
# ============================================================

def get_contact_info(sf: Salesforce, entry_number: str, logger: logging.Logger,
                     contact_id: str | None = None) -> tuple[str | None, str]:
    """ContactのId と Email を取得する。"""
    if contact_id:
        result = sf.query(f"SELECT Id, Email FROM Contact WHERE Id = '{contact_id}' LIMIT 1")
        if result['totalSize'] > 0:
            rec = result['records'][0]
            return rec['Id'], rec.get('Email') or ""

    safe = entry_number.replace("'", "\\'")
    for attempt in range(3):
        result = sf.query(
            f"SELECT Id, Email FROM Contact WHERE EntryNumber__c = '{safe}' LIMIT 1"
        )
        if result['totalSize'] > 0:
            rec = result['records'][0]
            return rec['Id'], rec.get('Email') or ""
        if attempt < 2:
            logger.info(f"  Contact検索リトライ中... ({attempt + 1}/3)")
            time.sleep(2)

    logger.warning(f"  Contact が見つかりません: EntryNumber__c={entry_number}")
    return None, ""


# ============================================================
# Upsert 事前チェック
# ============================================================

def pre_check(sf: Salesforce, records: list[dict], logger: logging.Logger) -> bool:
    """
    Upsert実行前に各レコードのEntryNumber__cをSalesforceで確認し、
    更新予定・新規作成予定・重複の可能性を事前に表示する。
    重複の可能性がある場合はユーザーに続行確認を求める。
    """
    logger.info("=" * 60)
    logger.info("【事前チェック】Upsert前の確認")
    logger.info("=" * 60)

    will_update        = []
    will_create        = []
    possible_duplicates = []

    for row in records:
        entry_number = row.get("エントリーNo.", "").strip()
        if not entry_number:
            continue

        last_name  = row.get("姓", "").strip()
        first_name = row.get("名", "").strip()
        safe_entry = entry_number.replace("'", "\\'")

        # EntryNumber__c で既存Contact を検索
        result = sf.query(
            f"SELECT Id, LastName, FirstName FROM Contact "
            f"WHERE EntryNumber__c = '{safe_entry}' LIMIT 1"
        )

        if result['totalSize'] > 0:
            rec = result['records'][0]
            sf_name = f"{rec['LastName']} {rec.get('FirstName', '')}".strip()
            will_update.append({
                "entry": entry_number,
                "name" : f"{last_name} {first_name}",
                "sf_name": sf_name,
            })
        else:
            # EntryNumber__c 未一致 → 新規作成予定
            # 同姓名のContactが存在するか確認
            if last_name:
                safe_last  = last_name.replace("'", "\\'")
                safe_first = first_name.replace("'", "\\'")
                dup_result = sf.query(
                    f"SELECT Id, LastName, FirstName, EntryNumber__c FROM Contact "
                    f"WHERE LastName = '{safe_last}' AND FirstName = '{safe_first}' LIMIT 5"
                )
                if dup_result['totalSize'] > 0:
                    for dup in dup_result['records']:
                        possible_duplicates.append({
                            "entry"         : entry_number,
                            "name"          : f"{last_name} {first_name}",
                            "existing_entry": dup.get('EntryNumber__c') or '（未設定）',
                        })
                    continue

            will_create.append({
                "entry": entry_number,
                "name" : f"{last_name} {first_name}",
            })

    # 結果表示
    logger.info(f"  更新予定         : {len(will_update)} 件")
    for r in will_update:
        logger.info(f"    ✓ {r['entry']}  {r['name']}  （SF登録名: {r['sf_name']}）")

    logger.info(f"  新規作成予定     : {len(will_create)} 件")
    for r in will_create:
        logger.info(f"    + {r['entry']}  {r['name']}")

    logger.info(f"  重複の可能性あり : {len(possible_duplicates)} 件")
    for r in possible_duplicates:
        logger.warning(
            f"    ⚠ {r['entry']}  {r['name']}  "
            f"← 同名のContactが既存（EntryNumber__c={r['existing_entry']}）"
        )

    logger.info("=" * 60)

    if possible_duplicates:
        logger.warning("重複の可能性があるレコードが存在します。")
        answer = input("続行する場合は 'y' を入力してください（中止: その他のキー）: ").strip().lower()
        if answer != 'y':
            logger.info("処理を中止しました。")
            return False

    return True


# ============================================================
# 取引先ID取得（キャッシュ付き）
# ============================================================

# 取引先名 → AccountId のキャッシュ（同じ名前は1回だけSOQLで検索）
_account_id_cache: dict[str, str | None] = {}

def get_account_id(sf: Salesforce, account_name: str, logger: logging.Logger) -> str | None:
    """取引先名でAccountIdをSOQLで検索する（キャッシュあり）。"""
    if account_name in _account_id_cache:
        return _account_id_cache[account_name]
    safe = account_name.replace("'", "\\'")
    result = sf.query(f"SELECT Id FROM Account WHERE Name = '{safe}' LIMIT 1")
    if result['totalSize'] == 0:
        logger.error(f"取引先が見つかりません: {account_name}")
        _account_id_cache[account_name] = None
        return None
    aid = result['records'][0]['Id']
    logger.info(f"取引先ID取得: {account_name} → {aid}")
    _account_id_cache[account_name] = aid
    return aid


def get_contact_account_id(sf: Salesforce, dpa_id: str, logger: logging.Logger) -> str | None:
    """DPA IDの先頭4桁から取引先名を決定し、AccountIdを返す。"""
    prefix = dpa_id[:4] if len(dpa_id) >= 4 else ""
    account_name = DPA_ID_ACCOUNT_MAP.get(prefix)
    if not account_name:
        logger.warning(f"  DPA ID先頭4桁 '{prefix}' に対応する取引先名がありません（マッピング未定義）")
        return None
    logger.info(f"  取引先マッピング: DPA ID先頭4桁={prefix} → {account_name}")
    return get_account_id(sf, account_name, logger)


# ============================================================
# 商談処理（Flow作成の商談を更新 or フォールバック新規作成）
# ============================================================

def update_or_create_opportunity(
    sf: Salesforce,
    row: dict,
    contact_id: str,
    csv_email: str,
    sf_email: str,
    account_id: str | None,
    logger: logging.Logger,
) -> bool:
    """
    Flow/Triggerが自動作成した商談を検索して更新する。
    見つからない場合は新規作成（フォールバック）。

    更新フィールド:
      - CloseDate          : 申請日 + 30日
      - Opportunity_email__c: CSVのW列のメール（空なら既存メール）
    """
    # 申請日 → CloseDate 計算
    appl_raw = row.get("申請日", "").strip()
    appl_sf  = convert_date(appl_raw)
    try:
        close_date = (
            datetime.strptime(appl_sf, "%Y-%m-%d") + timedelta(days=OPPORTUNITY_CLOSE_DAYS)
        ).strftime("%Y-%m-%d")
    except ValueError:
        close_date = appl_sf
        logger.warning(f"  申請日のパースに失敗: {appl_sf}、そのまま使用します")

    # メールアドレスの優先順位: CSVのW列 > Salesforce既存
    email_for_opp = csv_email if csv_email else sf_email
    if email_for_opp:
        source = "CSV" if csv_email else "Salesforce既存"
        logger.info(f"  商談メール（{source}）: {email_for_opp}")
    else:
        logger.info("  商談メール: 未設定（CSVもSalesforceも空）")

    # 更新データ
    update_data: dict = {
        "CloseDate"  : close_date,
        "StageName"  : "入金済み",   # 商談フェーズを入金済みに更新
    }
    if email_for_opp:
        update_data["Opportunity_email__c"] = email_for_opp

    # ---- Flow/Triggerが作成した商談を検索 ----
    logger.info(f"  Flow作成の商談を検索中（{FLOW_WAIT_SECONDS}秒待機）...")
    time.sleep(FLOW_WAIT_SECONDS)

    opp_id = None
    opp_name = ""
    for attempt in range(3):
        result = sf.query(
            f"SELECT Id, Name FROM Opportunity WHERE Contact__c = '{contact_id}' "
            f"ORDER BY CreatedDate DESC LIMIT 1"
        )
        if result['totalSize'] > 0:
            opp_id   = result['records'][0]['Id']
            opp_name = result['records'][0]['Name']
            break
        if attempt < 2:
            logger.info(f"  商談検索リトライ中... ({attempt + 1}/3)")
            time.sleep(3)

    # ---- 商談が見つかった場合 → 更新 ----
    if opp_id:
        try:
            sf.Opportunity.update(opp_id, update_data)
            logger.info(
                f"  商談更新成功: {opp_name} (ID: {opp_id})"
                f" CloseDate={close_date}"
            )
            return True
        except Exception as e:
            logger.error(f"  商談更新エラー: {e}")
            return False

    # ---- 商談が見つからない場合 → 新規作成（フォールバック） ----
    logger.warning("  Flow作成の商談が見つかりません。新規作成します（フォールバック）")
    if not account_id:
        logger.error("  取引先IDが取得できていないため商談を作成できません")
        return False

    last_name  = row.get("姓", "").strip()
    first_name = row.get("名", "").strip()
    opp_name_new = f"DPA資格更新認定料：技能会員（拡張会員）_{last_name} {first_name}"

    create_data: dict = {
        "Name"       : opp_name_new,
        "AccountId"  : account_id,
        "Contact__c" : contact_id,
        "Type"       : OPPORTUNITY_TYPE,
        "StageName"  : OPPORTUNITY_STAGE,
        "CloseDate"  : close_date,
    }
    if email_for_opp:
        create_data["Opportunity_email__c"] = email_for_opp

    try:
        result = sf.Opportunity.create(create_data)
        if result.get("success"):
            logger.info(f"  商談新規作成成功: {opp_name_new} (ID: {result['id']})")
            return True
        else:
            logger.error(f"  商談新規作成失敗: {result.get('errors')}")
            return False
    except Exception as e:
        logger.error(f"  商談新規作成エラー: {e}")
        return False


# ============================================================
# Upsert 実行（1件ずつ）＋ 商談更新
# ============================================================

def upsert_records(
    sf: Salesforce,
    records: list[dict],
    account_id: str | None,
    logger: logging.Logger,
):
    obj      = getattr(sf, SALESFORCE_OBJECT)
    total    = len(records)
    success  = 0
    skipped  = 0
    opp_ok   = 0
    opp_fail = 0
    errors   = []

    logger.info(
        f"Upsert 開始: 対象 {total} 件 / "
        f"オブジェクト={SALESFORCE_OBJECT} / 外部ID={EXTERNAL_ID_FIELD}"
    )
    logger.info("-" * 60)

    for i, row in enumerate(records, start=1):
        sf_record = map_record(row, logger)
        if sf_record is None:
            skipped += 1
            continue

        external_id_value = sf_record.get(EXTERNAL_ID_FIELD, "")

        # 外部IDをURLパス用に取り出し、ボディからは除外
        body = {k: v for k, v in sf_record.items() if k != EXTERNAL_ID_FIELD}

        # CSVのW列のメールアドレスをContactに設定
        csv_email = row.get(CSV_EMAIL_COLUMN, "").strip()
        if csv_email:
            body["Email"] = csv_email
            logger.info(f"  CSVのメールアドレスをContactに設定: {csv_email}")

        # DPA IDの先頭4桁から取引先（AccountId）を設定
        dpa_id = row.get("取引先責任者：取引先ID", "").strip()
        if dpa_id:
            contact_account_id = get_contact_account_id(sf, dpa_id, logger)
            if contact_account_id:
                body["AccountId"] = contact_account_id

        # 実地修了日(3級)と同じ値をセットするフィールド群
        if "jittisyuuryou_3kyu__c" in body:
            jitti_date = body["jittisyuuryou_3kyu__c"]
            body["GinoNinshoKaishi__c"]      = jitti_date   # 技能認証開始日
            body["SaishuHokenKaishibi__c"]   = jitti_date   # 最終保険開始日
            body["syutokubi_3kyu__c"]        = jitti_date   # 取得日(3級)
            logger.info(f"  技能認証開始日・最終保険開始日をセット: {jitti_date}")

        # 所有資格(3級) を固定値でセット
        body["Shoyushikaku_3kyu__c"]   = "ドローン操縦士回転翼スペシャリスト"

        # アカウント作成完了フラグをTrueにセット
        body["CreateAccountNotice__c"] = True

        # Toi1__c（問1）・Toi3__c（問3）はスクリプトでは設定しない
        # ※ 「いいえ」にすると保険種別個人フローが起動してしまうため
        # ※ デフォルト「はい」のままにしておき、ユーザーが手動で保険種別を選択する


        try:
            raw = obj.upsert(
                f"{EXTERNAL_ID_FIELD}/{external_id_value}",
                body,
                raw_response=True,
            )
            status_code    = raw.status_code
            new_contact_id = None
            if status_code == 201:
                status = "新規作成"
                try:
                    new_contact_id = raw.json().get("id")
                except Exception:
                    pass
            elif status_code == 200:
                status = "更新"
            else:
                raise Exception(f"予期しないステータスコード: {status_code} / {raw.text}")

            logger.info(
                f"[{i}/{total}] Contact {status} 成功 - "
                f"{EXTERNAL_ID_FIELD}={external_id_value}"
                + (f" (ID: {new_contact_id})" if new_contact_id else "")
            )
            success += 1

            # 商談更新（Flow作成分を検索して更新、なければ新規作成）
            contact_id, sf_email = get_contact_info(
                sf, external_id_value, logger, contact_id=new_contact_id
            )
            if contact_id:
                ok = update_or_create_opportunity(
                    sf, row, contact_id, csv_email, sf_email, account_id, logger
                )
                if ok:
                    opp_ok += 1
                else:
                    opp_fail += 1
            else:
                logger.warning("  ContactIDが取得できないため商談処理をスキップします")
                opp_fail += 1

        except Exception as e:
            msg = (
                f"[{i}/{total}] エラー - "
                f"{EXTERNAL_ID_FIELD}={external_id_value} | {e}"
            )
            logger.error(msg)
            errors.append({
                "行番号": i,
                EXTERNAL_ID_FIELD: external_id_value,
                "エラー内容": str(e),
            })

    # サマリ
    logger.info("=" * 60)
    logger.info("【実行結果サマリ】")
    logger.info(f"  対象件数       : {total} 件")
    logger.info(f"  Contact 成功   : {success} 件")
    logger.info(f"  スキップ       : {skipped} 件（外部ID空欄）")
    logger.info(f"  Contact エラー : {len(errors)} 件")
    logger.info(f"  商談 更新成功  : {opp_ok} 件")
    logger.info(f"  商談 更新失敗  : {opp_fail} 件")
    logger.info("=" * 60)

    if errors:
        logger.warning("【エラー詳細】")
        for err in errors:
            logger.warning(
                f"  行{err['行番号']}: "
                f"{EXTERNAL_ID_FIELD}={err[EXTERNAL_ID_FIELD]} → {err['エラー内容']}"
            )

    return success, skipped, errors


# ============================================================
# エラーCSV 出力
# ============================================================

def save_error_log(errors: list[dict], log_dir: str, logger: logging.Logger):
    if not errors:
        return
    timestamp  = datetime.now().strftime("%Y%m%d_%H%M%S")
    error_file = Path(log_dir) / f"upsert_error_{timestamp}.csv"
    with open(error_file, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["行番号", EXTERNAL_ID_FIELD, "エラー内容"]
        )
        writer.writeheader()
        writer.writerows(errors)
    logger.info(f"エラーログを保存しました: {error_file}")


# ============================================================
# メイン
# ============================================================

def main():
    logger = setup_logger(RESULT_LOG_DIR)
    logger.info("===== Salesforce Upsert 自動化スクリプト 開始 =====")

    # 1. Salesforce 接続
    sf = connect_salesforce(logger)

    # 2. フォールバック用の取引先IDを取得
    logger.info(f"取引先ID を検索中: {OPPORTUNITY_ACCOUNT_NAME}")
    account_id = get_account_id(sf, OPPORTUNITY_ACCOUNT_NAME, logger)

    # 3. CSV 読み込み
    records = load_csv(CSV_FILE_PATH, logger)

    # 4. 事前チェック
    if not pre_check(sf, records, logger):
        sys.exit(0)

    # 5. Upsert 実行 ＋ 商談更新
    success, skipped, errors = upsert_records(sf, records, account_id, logger)

    # 6. エラーログ保存
    save_error_log(errors, RESULT_LOG_DIR, logger)

    logger.info("===== 処理完了 =====")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()