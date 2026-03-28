"""
米游社(MiYouShe) 중국서버 자동 출석체크 프로그램
================================================
지원 게임: 붕괴: 스타레일, 원신, 젠레스 존 제로, 붕괴3rd (국복/CN 서버)

사용법:
  1. config.json에 쿠키 정보를 입력하세요
  2. python miyoushe_checkin.py             → 즉시 1회 출석체크
  3. python miyoushe_checkin.py --schedule  → 매일 자동 출석 (스케줄러)
  4. python miyoushe_checkin.py --info      → 출석 현황 확인
  5. python miyoushe_checkin.py --guide     → 쿠키 획득 방법 안내

⚠️ 주의: 중국서버(米游社) 전용입니다.
⚠️ 쿠키를 절대 다른 사람과 공유하지 마세요!
"""

import json
import time
import sys
import os
import re
import uuid
import hashlib
import string
import random
import argparse
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

try:
    import requests
except ImportError:
    print("❌ requests 라이브러리가 필요합니다. 설치: pip install requests")
    sys.exit(1)

try:
    import schedule
except ImportError:
    schedule = None

try:
    from colorama import init, Fore, Style
    init(autoreset=True)
except ImportError:
    class Fore:
        RED = GREEN = YELLOW = CYAN = MAGENTA = WHITE = BLUE = RESET = ""
    class Style:
        BRIGHT = RESET_ALL = ""


# ─── 상수 정의 ───────────────────────────────────────────────────────────────

SCRIPT_DIR = Path(__file__).parent
CONFIG_PATH = SCRIPT_DIR / "config.json"
LOG_PATH = SCRIPT_DIR / "checkin.log"

KST = timezone(timedelta(hours=9))
CST = timezone(timedelta(hours=8))  # 중국 표준시

# ─── 米游社 API 설정 (중국서버) ──────────────────────────────────────────────

# 출석체크 API 엔드포인트 (event/luna - CN서버 검증 완료)
SIGN_URL = "https://api-takumi.mihoyo.com/event/luna/sign"
SIGN_INFO_URL = "https://api-takumi.mihoyo.com/event/luna/info"
SIGN_HOME_URL = "https://api-takumi.mihoyo.com/event/luna/home"

# 사용자 게임 역할 조회 API
ROLE_URL = "https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie"

# 토큰 관련 API
MULTI_TOKEN_URL = "https://api-takumi.mihoyo.com/auth/api/getMultiTokenByLoginTicket"
COOKIE_TOKEN_URL = "https://api-takumi.mihoyo.com/auth/api/getCookieAccountInfoBySToken"

# DS 생성용 설정
# 米游社 앱 버전 및 salt (주기적으로 변경됨 - 작동 안되면 업데이트 필요)
APP_VERSION = "2.75.1"
CLIENT_TYPE = "5"  # 4=PC웹, 5=모바일웹, 2=안드로이드
# salt for sign (web) - 이 값은 米游社 버전 업데이트 시 변경될 수 있습니다
SALT = "YVEIkzDFNHLeKXLxzqCA9TzxCpWwbIbk"

# 게임별 act_id 및 정보 (모든 미호요 게임 지원, CN 서버 검증 완료)
GAMES = {
    "honkai_starrail": {
        "name": "붕괴: 스타레일 (CN)",
        "name_cn": "崩坏：星穹铁道",
        "act_id": "e202304121516551",
        "game_biz": "hkrpg_cn",
        "icon": "🚄",
    },
    "genshin_impact": {
        "name": "원신 (CN)",
        "name_cn": "原神",
        "act_id": "e202311201442471",
        "game_biz": "hk4e_cn",
        "icon": "🌟",
    },
    "zenless_zone_zero": {
        "name": "젠레스 존 제로 (CN)",
        "name_cn": "绝区零",
        "act_id": "e202406242138391",
        "game_biz": "nap_cn",
        "icon": "📺",
    },
    "honkai_impact_3rd": {
        "name": "붕괴3rd (CN)",
        "name_cn": "崩坏3",
        "act_id": "e202306201626331",
        "game_biz": "bh3_cn",
        "icon": "⚡",
    },
    "honkai_gakuen2": {
        "name": "붕괴학원2 (CN)",
        "name_cn": "崩坏学园2",
        "act_id": "e202203291431091",
        "game_biz": "bh2_cn",
        "icon": "🎓",
    },
    "tears_of_themis": {
        "name": "미해결 사건부 (CN)",
        "name_cn": "未定事件簿",
        "act_id": "e202202251749321",
        "game_biz": "nxx_cn",
        "icon": "🔍",
    },
}

# 리전 매핑
REGION_MAP = {
    "hkrpg_cn": ["prod_gf_cn", "prod_official_cn"],
    "hk4e_cn": ["cn_gf01", "cn_qd01"],
    "nap_cn": ["prod_gf_cn"],
    "bh3_cn": ["ios01", "android01", "bb01", "pc01"],
    "bh2_cn": ["android01", "ios01", "pc01"],
    "nxx_cn": ["prod_gf_cn"],
}


# ─── DS 서명 생성 ────────────────────────────────────────────────────────────

def generate_ds(salt: str = SALT, body: str = "", query: str = "") -> str:
    """
    米游社 API의 DS (Dynamic Secret) 서명을 생성합니다.
    DS = timestamp,random_str,md5(salt=xxx&t=xxx&r=xxx&b=xxx&q=xxx)
    """
    t = str(int(time.time()))
    r = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    text = f"salt={salt}&t={t}&r={r}&b={body}&q={query}"
    c = hashlib.md5(text.encode("utf-8")).hexdigest()
    return f"{t},{r},{c}"


def generate_device_id() -> str:
    """일관된 디바이스 ID를 생성합니다 (설정 파일 기반)."""
    device_file = SCRIPT_DIR / ".device_id"
    if device_file.exists():
        return device_file.read_text().strip()
    device_id = str(uuid.uuid4())
    device_file.write_text(device_id)
    return device_id


# ─── 로깅 설정 ───────────────────────────────────────────────────────────────

def setup_logging():
    logger = logging.getLogger("miyoushe_checkin")
    logger.setLevel(logging.INFO)
    fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    ))
    if not logger.handlers:
        logger.addHandler(fh)
    return logger


logger = setup_logging()


# ─── 쿠키 파싱 ───────────────────────────────────────────────────────────────

def parse_cookie(cookie_str: str) -> dict:
    """쿠키 문자열을 딕셔너리로 파싱합니다."""
    cookies = {}
    if not cookie_str:
        return cookies
    for item in cookie_str.split(";"):
        item = item.strip()
        if "=" in item:
            key, _, value = item.partition("=")
            cookies[key.strip()] = value.strip()
    return cookies


def get_cookie_value(cookie_dict: dict, key: str) -> str:
    """쿠키 딕셔너리에서 값을 가져옵니다."""
    return cookie_dict.get(key, "")


def extract_uid_from_cookie(cookie_dict: dict) -> str:
    """쿠키에서 사용자 ID를 추출합니다."""
    for key in ["ltuid_v2", "ltuid", "account_id_v2", "account_id", "stuid"]:
        val = get_cookie_value(cookie_dict, key)
        if val:
            return val
    return ""


# ─── 설정 로드 ───────────────────────────────────────────────────────────────

def load_config():
    if not CONFIG_PATH.exists():
        print(f"{Fore.RED}❌ config.json 파일을 찾을 수 없습니다!")
        print(f"{Fore.YELLOW}📝 config.json 파일을 만들고 쿠키 정보를 입력해주세요.")
        sys.exit(1)

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)

    cookie_raw = config.get("cookie", "")
    if not cookie_raw or "여기에" in cookie_raw:
        print(f"{Fore.RED}❌ config.json에 쿠키를 입력해주세요!")
        print()
        print_cookie_guide()
        sys.exit(1)

    return config


# ─── 쿠키 획득 가이드 ────────────────────────────────────────────────────────

def print_cookie_guide():
    print(f"{Fore.CYAN}{'='*65}")
    print(f"{Fore.CYAN}{Style.BRIGHT}  🍪 米游社(MiYouShe) 쿠키 획득 방법 (중국서버)")
    print(f"{Fore.CYAN}{'='*65}")
    print()
    print(f"  {Fore.WHITE}[방법 1] 브라우저 콘솔 (권장)")
    print(f"  {'─'*55}")
    print()
    print(f"  {Fore.WHITE}1. 브라우저에서 아래 주소로 접속하고 로그인하세요:")
    print(f"     {Fore.GREEN}https://www.miyoushe.com/ys")
    print()
    print(f"  {Fore.WHITE}2. 로그인 후, {Fore.YELLOW}F12{Fore.WHITE} 키를 눌러 개발자 도구를 엽니다.")
    print()
    print(f"  {Fore.WHITE}3. {Fore.YELLOW}Console (콘솔){Fore.WHITE} 탭에서 아래 코드를 입력:")
    print()
    print(f"     {Fore.GREEN}document.cookie")
    print()
    print(f"  {Fore.WHITE}4. 출력된 전체 쿠키 문자열을 복사하여")
    print(f"     {Fore.YELLOW}config.json{Fore.WHITE}의 {Fore.YELLOW}\"cookie\"{Fore.WHITE} 값에 붙여넣으세요.")
    print()
    print(f"  {Fore.WHITE}[방법 2] 네트워크 탭에서 추출")
    print(f"  {'─'*55}")
    print()
    print(f"  {Fore.WHITE}1. miyoushe.com에 로그인")
    print(f"  {Fore.WHITE}2. {Fore.YELLOW}F12{Fore.WHITE} → {Fore.YELLOW}Network{Fore.WHITE} 탭 열기")
    print(f"  {Fore.WHITE}3. 페이지 새로고침")
    print(f"  {Fore.WHITE}4. 아무 요청 클릭 → Request Headers에서 {Fore.YELLOW}Cookie{Fore.WHITE} 값 복사")
    print()
    print(f"  {Fore.RED}{'─'*55}")
    print(f"  {Fore.RED}⚠️  필수 쿠키 항목:")
    print(f"     {Fore.YELLOW}• ltoken_v2 / ltoken{Fore.WHITE}  (인증 토큰)")
    print(f"     {Fore.YELLOW}• ltuid_v2 / ltuid{Fore.WHITE}    (사용자 ID)")
    print(f"     {Fore.YELLOW}• cookie_token_v2{Fore.WHITE}     (선택, 있으면 더 안정적)")
    print()
    print(f"  {Fore.RED}⚠️  쿠키를 절대 다른 사람과 공유하지 마세요!")
    print(f"  {Fore.RED}⚠️  쿠키가 만료되면 다시 획득해야 합니다.")
    print(f"  {Fore.RED}⚠️  米游社 앱에서 비밀번호 변경 시 쿠키가 무효화됩니다.")
    print(f"{Fore.CYAN}{'='*65}")
    print()


# ─── API 클라이언트 ──────────────────────────────────────────────────────────

class MiYouSheClient:
    """米游社 API 클라이언트 (중국서버 전용)"""

    def __init__(self, config: dict):
        self.config = config
        self.cookie_str = config["cookie"]
        self.cookie_dict = parse_cookie(self.cookie_str)
        self.uid = extract_uid_from_cookie(self.cookie_dict)
        self.lang = config.get("settings", {}).get("language", "zh-cn")
        self.retry_count = config.get("settings", {}).get("retry_count", 3)
        self.retry_delay = config.get("settings", {}).get("retry_delay_seconds", 60)
        self.device_id = generate_device_id()

        self.session = requests.Session()
        self.session.headers.update(self._build_headers())

    def _build_headers(self, body: str = "", query: str = "") -> dict:
        """API 요청 헤더를 구성합니다."""
        return {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Cookie": self.cookie_str,
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Mobile Safari/537.36 "
                f"miHoYoBBS/{APP_VERSION}"
            ),
            "x-rpc-app_version": APP_VERSION,
            "x-rpc-client_type": CLIENT_TYPE,
            "x-rpc-device_id": self.device_id,
            "x-rpc-platform": "android",
            "x-rpc-sys_version": "13",
            "x-rpc-channel": "miyousheluodi",
            "x-rpc-device_model": "Pixel 7",
            "x-rpc-device_name": "Pixel",
            "DS": generate_ds(body=body, query=query),
        }

    def _request(self, method: str, url: str, **kwargs) -> dict:
        """API 요청을 수행합니다. DS 헤더를 매번 새로 생성합니다."""
        body_str = ""
        query_str = ""

        if "json" in kwargs and kwargs["json"]:
            body_str = json.dumps(kwargs["json"], separators=(",", ":"))

        if "params" in kwargs and kwargs["params"]:
            query_str = "&".join(f"{k}={v}" for k, v in sorted(kwargs["params"].items()))

        # DS와 함께 헤더 갱신
        headers = self._build_headers(body=body_str, query=query_str)
        self.session.headers.update(headers)

        try:
            if method.upper() == "GET":
                resp = self.session.get(url, params=kwargs.get("params"), timeout=30)
            else:
                resp = self.session.post(url, json=kwargs.get("json"), timeout=30)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.RequestException as e:
            return {"retcode": -1, "message": str(e)}

    def get_game_roles(self, game_biz: str) -> list:
        """게임 캐릭터(역할) 목록을 조회합니다."""
        params = {"game_biz": game_biz}
        resp = self._request("GET", ROLE_URL, params=params)

        if resp.get("retcode") == 0:
            return resp.get("data", {}).get("list", [])
        else:
            logger.warning(f"역할 조회 실패 ({game_biz}): {resp.get('message', 'unknown')}")
            return []

    def get_sign_info(self, game_key: str, region: str = "", game_uid: str = "") -> dict:
        """출석 현황을 조회합니다."""
        game = GAMES[game_key]
        params = {
            "act_id": game["act_id"],
            "lang": self.lang,
        }
        if region:
            params["region"] = region
        if game_uid:
            params["uid"] = game_uid

        return self._request("GET", SIGN_INFO_URL, params=params)

    def get_rewards(self, game_key: str) -> dict:
        """이번 달 보상 목록을 조회합니다."""
        game = GAMES[game_key]
        params = {
            "act_id": game["act_id"],
            "lang": self.lang,
        }
        return self._request("GET", SIGN_HOME_URL, params=params)

    def sign(self, game_key: str, region: str = "", game_uid: str = "") -> dict:
        """출석체크를 수행합니다."""
        game = GAMES[game_key]
        payload = {
            "act_id": game["act_id"],
            "lang": self.lang,
        }
        if region:
            payload["region"] = region
        if game_uid:
            payload["uid"] = game_uid

        for attempt in range(1, self.retry_count + 1):
            result = self._request("POST", SIGN_URL, json=payload)
            retcode = result.get("retcode", -1)

            if retcode == 0:
                return result
            elif retcode == -5003:
                return result  # 이미 출석 완료
            elif retcode == -10001:
                logger.error(f"[{game['name']}] 쿠키 만료 또는 잘못된 요청 (retcode=-10001)")
                return result
            elif retcode == -500007:
                # 서버 점검 중 - 재시도 불필요
                logger.warning(f"[{game['name']}] 출석 기능 점검 중 (-500007)")
                return result
            elif retcode == -500001 or retcode == -500004:
                # 활동 미시작 또는 종료
                logger.warning(f"[{game['name']}] 활동 미시작/종료 ({retcode})")
                return result
            else:
                logger.warning(
                    f"[{game['name']}] 시도 {attempt}/{self.retry_count}: "
                    f"retcode={retcode}, msg={result.get('message', 'unknown')}"
                )
                if "验证码" in result.get("message", "") or retcode == -1035:
                    logger.warning(f"[{game['name']}] ⚠️ 캡차(验证码) 감지! 수동 출석 필요")
                    return result
                if attempt < self.retry_count:
                    time.sleep(self.retry_delay)

        return {"retcode": -1, "message": "모든 재시도 실패"}


# ─── 출석체크 실행 ───────────────────────────────────────────────────────────

def run_checkin(config: dict, silent: bool = False):
    """모든 활성화된 게임의 출석체크를 수행합니다."""
    now_kst = datetime.now(KST)
    now_cst = datetime.now(CST)
    timestamp = now_kst.strftime("%Y-%m-%d %H:%M:%S KST")
    timestamp_cn = now_cst.strftime("(%H:%M CST)")

    if not silent:
        print()
        print(f"{Fore.CYAN}{'='*60}")
        print(f"{Fore.CYAN}{Style.BRIGHT}  🎮 米游社 자동 출석체크 (중국서버)")
        print(f"{Fore.CYAN}  📅 {timestamp} {timestamp_cn}")
        print(f"{Fore.CYAN}{'='*60}")
        print()

    logger.info(f"=== 출석체크 시작: {timestamp} ===")

    client = MiYouSheClient(config)
    games_config = config.get("games", {})

    # 쿠키 유효성 간단 체크
    if not client.uid:
        if not silent:
            print(f"  {Fore.RED}❌ 쿠키에서 사용자 ID를 찾을 수 없습니다!")
            print(f"  {Fore.YELLOW}   쿠키를 다시 확인해주세요.")
        logger.error("쿠키에서 사용자 ID를 찾을 수 없음")
        return {}

    if not silent:
        print(f"  {Fore.WHITE}👤 사용자 ID: {Fore.CYAN}{client.uid}")
        print()

    results = {}
    success_count = 0
    fail_count = 0
    skip_count = 0
    captcha_count = 0

    for game_key, game_info in GAMES.items():
        if not games_config.get(game_key, False):
            continue

        icon = game_info["icon"]
        name = game_info["name"]
        game_biz = game_info["game_biz"]

        if not silent:
            print(f"  {icon} {Fore.WHITE}{Style.BRIGHT}{name}")

        # 1. 게임 역할(캐릭터) 조회
        roles = client.get_game_roles(game_biz)
        if not roles:
            if not silent:
                print(f"     {Fore.YELLOW}⚠️ 게임 캐릭터를 찾을 수 없습니다 (미등록 또는 미플레이)")
            logger.info(f"[{name}] 게임 캐릭터 없음, 건너뜀")
            results[game_key] = "no_role"
            continue

        # 각 역할(서버)별로 출석 처리
        for role in roles:
            role_uid = role.get("game_uid", "")
            role_region = role.get("region", "")
            role_nickname = role.get("nickname", "???")
            role_level = role.get("level", "?")
            region_name = role.get("region_name", role_region)

            if not silent:
                print(f"     {Fore.WHITE}캐릭터: {Fore.CYAN}{role_nickname} "
                      f"{Fore.WHITE}(Lv.{role_level}, {region_name}, UID:{role_uid})")

            # 2. 출석 상태 확인
            info_resp = client.get_sign_info(game_key, region=role_region, game_uid=role_uid)
            info_data = info_resp.get("data", {})

            if info_resp.get("retcode") == 0 and info_data.get("is_sign"):
                total_days = info_data.get("total_sign_day", "?")
                if not silent:
                    print(f"     →  {Fore.YELLOW}✅ 이미 출석 완료 (총 {total_days}일)")
                logger.info(f"[{name}] {role_nickname} 이미 출석 완료 (총 {total_days}일)")
                results[f"{game_key}_{role_uid}"] = "already_signed"
                skip_count += 1
                time.sleep(2)
                continue

            # 3. 출석 시도
            time.sleep(random.uniform(2, 5))  # 봇 감지 방지를 위한 랜덤 딜레이
            result = client.sign(game_key, region=role_region, game_uid=role_uid)
            retcode = result.get("retcode", -1)

            if retcode == 0:
                # 보상 정보 확인
                reward_text = ""
                rewards_resp = client.get_rewards(game_key)
                if rewards_resp.get("retcode") == 0:
                    awards = rewards_resp.get("data", {}).get("awards", [])
                    new_info = client.get_sign_info(game_key, region=role_region, game_uid=role_uid)
                    total_days = new_info.get("data", {}).get("total_sign_day", 0)
                    if awards and 0 < total_days <= len(awards):
                        today_reward = awards[total_days - 1]
                        reward_name = today_reward.get("name", "???")
                        reward_cnt = today_reward.get("cnt", "?")
                        reward_text = f" → {reward_name} x{reward_cnt}"

                if not silent:
                    print(f"     →  {Fore.GREEN}✅ 출석 성공!{reward_text}")
                logger.info(f"[{name}] {role_nickname} 출석 성공!{reward_text}")
                results[f"{game_key}_{role_uid}"] = "success"
                success_count += 1

            elif retcode == -5003:
                if not silent:
                    print(f"     →  {Fore.YELLOW}✅ 이미 출석 완료")
                logger.info(f"[{name}] {role_nickname} 이미 출석 완료 (-5003)")
                results[f"{game_key}_{role_uid}"] = "already_signed"
                skip_count += 1

            elif retcode == -1035 or "验证码" in result.get("message", ""):
                if not silent:
                    print(f"     →  {Fore.MAGENTA}🔒 캡차(验证码) 감지! 수동 출석이 필요합니다.")
                    print(f"        {Fore.WHITE}米游社 앱에서 직접 출석해주세요.")
                logger.warning(f"[{name}] {role_nickname} 캡차 감지 - 수동 출석 필요")
                results[f"{game_key}_{role_uid}"] = "captcha"
                captcha_count += 1

            elif retcode == -10001:
                if not silent:
                    print(f"     →  {Fore.RED}❌ 쿠키 만료! 새 쿠키를 입력해주세요.")
                logger.error(f"[{name}] 쿠키 만료")
                results[f"{game_key}_{role_uid}"] = "cookie_expired"
                fail_count += 1
                # 쿠키 만료 시 더 이상 시도하지 않음
                if not silent:
                    print()
                    print(f"  {Fore.RED}⚠️ 쿠키가 만료되어 나머지 게임을 건너뜁니다.")
                    print(f"  {Fore.YELLOW}   config.json에 새 쿠키를 입력하고 다시 실행하세요.")
                return results

            elif retcode == -500007:
                # 서버 점검 중 - 이 게임의 나머지 캐릭터도 모두 건너뜀
                msg = result.get("message", "출석 기능 점검 중")
                if not silent:
                    print(f"     →  {Fore.YELLOW}🔧 서버 점검 중: {msg}")
                    if len(roles) > 1:
                        print(f"        {Fore.YELLOW}이 게임의 나머지 캐릭터도 건너뜁니다.")
                logger.warning(f"[{name}] 서버 점검 중 (-500007), 이 게임 건너뜀")
                results[f"{game_key}_{role_uid}"] = "maintenance"
                skip_count += 1
                break  # 이 게임의 나머지 캐릭터 전부 스킵

            elif retcode in (-500001, -500004):
                # 활동 미시작 또는 종료
                msg = result.get("message", "활동 미시작/종료")
                if not silent:
                    print(f"     →  {Fore.YELLOW}⏸️ 활동 미시작/종료: {msg}")
                logger.warning(f"[{name}] 활동 미시작/종료 ({retcode})")
                results[f"{game_key}_{role_uid}"] = "inactive"
                skip_count += 1
                break  # 이 게임의 나머지 캐릭터 전부 스킵

            else:
                msg = result.get("message", "알 수 없는 에러")
                if not silent:
                    print(f"     →  {Fore.RED}❌ 실패: {msg} (code: {retcode})")
                logger.error(f"[{name}] {role_nickname} 출석 실패: retcode={retcode}, msg={msg}")
                results[f"{game_key}_{role_uid}"] = "failed"
                fail_count += 1

            time.sleep(random.uniform(3, 6))

        if not silent:
            print()

    # 결과 요약
    if not silent:
        print(f"{Fore.CYAN}{'─'*60}")
        print(f"  📊 결과: ", end="")
        parts = []
        if success_count:
            parts.append(f"{Fore.GREEN}성공 {success_count}")
        if skip_count:
            parts.append(f"{Fore.YELLOW}이미완료 {skip_count}")
        if captcha_count:
            parts.append(f"{Fore.MAGENTA}캡차 {captcha_count}")
        if fail_count:
            parts.append(f"{Fore.RED}실패 {fail_count}")
        print(f"{Fore.WHITE} | ".join(parts) if parts else f"{Fore.YELLOW}활성화된 게임 없음")
        print(f"{Fore.CYAN}{'='*60}")
        print()

    logger.info(
        f"결과: 성공={success_count}, 이미완료={skip_count}, "
        f"캡차={captcha_count}, 실패={fail_count}"
    )

    return results


# ─── 출석 현황 조회 ──────────────────────────────────────────────────────────

def show_info(config: dict):
    print()
    print(f"{Fore.CYAN}{'='*60}")
    print(f"{Fore.CYAN}{Style.BRIGHT}  📋 米游社 출석 현황 (중국서버)")
    print(f"{Fore.CYAN}{'='*60}")
    print()

    client = MiYouSheClient(config)
    games_config = config.get("games", {})

    if not client.uid:
        print(f"  {Fore.RED}❌ 쿠키에서 사용자 ID를 찾을 수 없습니다!")
        return

    print(f"  {Fore.WHITE}👤 사용자 ID: {Fore.CYAN}{client.uid}")
    print()

    for game_key, game_info in GAMES.items():
        if not games_config.get(game_key, False):
            continue

        icon = game_info["icon"]
        name = game_info["name"]
        game_biz = game_info["game_biz"]

        print(f"  {icon} {Fore.WHITE}{Style.BRIGHT}{name}")

        roles = client.get_game_roles(game_biz)
        if not roles:
            print(f"     {Fore.YELLOW}캐릭터 없음")
            print()
            continue

        for role in roles:
            role_uid = role.get("game_uid", "")
            role_region = role.get("region", "")
            role_nickname = role.get("nickname", "???")
            role_level = role.get("level", "?")
            region_name = role.get("region_name", role_region)

            print(f"     {Fore.WHITE}캐릭터: {Fore.CYAN}{role_nickname} "
                  f"{Fore.WHITE}(Lv.{role_level}, {region_name})")
            print(f"     {'─'*40}")

            info_resp = client.get_sign_info(game_key, region=role_region, game_uid=role_uid)

            if info_resp.get("retcode") != 0:
                msg = info_resp.get("message", "알 수 없는 에러")
                print(f"     {Fore.RED}❌ 조회 실패: {msg}")
                print()
                continue

            data = info_resp.get("data", {})
            is_sign = data.get("is_sign", False)
            total_days = data.get("total_sign_day", 0)
            missed_days = data.get("sign_cnt_missed", 0)

            status = f"{Fore.GREEN}✅ 완료" if is_sign else f"{Fore.RED}❌ 미완료"
            print(f"     오늘 출석: {status}")
            print(f"     {Fore.WHITE}이번 달 누적: {Fore.CYAN}{total_days}일")
            if missed_days > 0:
                print(f"     {Fore.WHITE}놓친 날: {Fore.RED}{missed_days}일")

            # 보상 확인
            rewards_resp = client.get_rewards(game_key)
            if rewards_resp.get("retcode") == 0:
                awards = rewards_resp.get("data", {}).get("awards", [])
                if awards and total_days <= len(awards):
                    if is_sign and total_days > 0:
                        today_reward = awards[total_days - 1]
                        label = "오늘 보상"
                    else:
                        today_reward = awards[total_days]
                        label = "다음 보상"
                    reward_name = today_reward.get("name", "???")
                    reward_cnt = today_reward.get("cnt", "?")
                    print(f"     {Fore.WHITE}{label}: {Fore.MAGENTA}{reward_name} x{reward_cnt}")

            print()
            time.sleep(1)

    print(f"{Fore.CYAN}{'='*60}")
    print()


# ─── 스케줄러 ────────────────────────────────────────────────────────────────

def run_scheduler(config: dict):
    if schedule is None:
        print(f"{Fore.RED}❌ schedule 라이브러리가 필요합니다.")
        print(f"{Fore.YELLOW}   설치: pip install schedule")
        sys.exit(1)

    check_time = config.get("settings", {}).get("check_time", "00:10")

    print()
    print(f"{Fore.CYAN}{'='*60}")
    print(f"{Fore.CYAN}{Style.BRIGHT}  ⏰ 米游社 자동 출석 스케줄러 (중국서버)")
    print(f"{Fore.CYAN}{'='*60}")
    print()
    print(f"  {Fore.WHITE}매일 {Fore.GREEN}{check_time}{Fore.WHITE} (KST)에 출석체크를 수행합니다.")
    print(f"  {Fore.WHITE}(중국시간 기준 자정에 초기화됩니다)")
    print(f"  {Fore.YELLOW}종료하려면 Ctrl+C를 누르세요.")
    print()

    games_config = config.get("games", {})
    print(f"  {Fore.WHITE}활성화된 게임:")
    for game_key, game_info in GAMES.items():
        if games_config.get(game_key, False):
            print(f"    {game_info['icon']} {game_info['name']}")
    print()
    print(f"{Fore.CYAN}{'='*60}")
    print()

    logger.info(f"스케줄러 시작: 매일 {check_time}에 출석체크 수행")

    def scheduled_job():
        print(f"\n{Fore.CYAN}⏰ 스케줄된 출석체크 시작...")
        try:
            run_checkin(config)
        except Exception as e:
            logger.error(f"스케줄 작업 실패: {e}")
            print(f"{Fore.RED}❌ 출석체크 중 오류: {e}")

    schedule.every().day.at(check_time).do(scheduled_job)

    print(f"{Fore.YELLOW}🔄 시작 시 즉시 1회 출석체크를 수행합니다...")
    scheduled_job()

    try:
        while True:
            schedule.run_pending()
            next_run = schedule.next_run()
            now = datetime.now()
            remaining = next_run - now
            hours, remainder = divmod(int(remaining.total_seconds()), 3600)
            minutes, seconds = divmod(remainder, 60)

            sys.stdout.write(
                f"\r  {Fore.WHITE}다음 출석까지: "
                f"{Fore.CYAN}{hours:02d}시간 {minutes:02d}분 {seconds:02d}초"
                f"   "
            )
            sys.stdout.flush()
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"\n\n{Fore.YELLOW}👋 스케줄러를 종료합니다.")
        logger.info("스케줄러 종료 (사용자 중단)")


# ─── Windows 작업 스케줄러 ───────────────────────────────────────────────────

def register_windows_task(config: dict):
    check_time = config.get("settings", {}).get("check_time", "00:10")
    python_path = sys.executable
    script_path = Path(__file__).resolve()
    task_name = "MiYouShe_AutoCheckin_CN"

    cmd = (
        f'schtasks /create /tn "{task_name}" '
        f'/tr "\\"{python_path}\\" \\"{script_path}\\"" '
        f"/sc daily /st {check_time} "
        f"/f"
    )

    print()
    print(f"{Fore.CYAN}{'='*60}")
    print(f"{Fore.CYAN}{Style.BRIGHT}  📅 Windows 작업 스케줄러 등록")
    print(f"{Fore.CYAN}{'='*60}")
    print()
    print(f"  {Fore.WHITE}다음 명령어를 {Fore.YELLOW}관리자 권한{Fore.WHITE}으로 실행하세요:")
    print()
    print(f"  {Fore.GREEN}{cmd}")
    print()
    print(f"  {Fore.WHITE}작업 삭제:")
    print(f"  {Fore.RED}schtasks /delete /tn \"{task_name}\" /f")
    print()
    print(f"{Fore.CYAN}{'='*60}")
    print()


# ─── 메인 ────────────────────────────────────────────────────────────────────

def print_banner():
    banner = f"""
{Fore.CYAN}{Style.BRIGHT}
  ╔══════════════════════════════════════════════════════════════╗
  ║                                                              ║
  ║   🎮  米游社(MiYouShe) 자동 출석체크  🎮                    ║
  ║   ── 중국서버(CN) 전용 ──                                    ║
  ║                                                              ║
  ║   🚄 스타레일  🌟 원신      📺 젠레스 존 제로               ║
  ║   ⚡ 붕괴3rd   🎓 붕괴학원2  🔍 미해결 사건부               ║
  ║                                                              ║
  ╚══════════════════════════════════════════════════════════════╝
{Style.RESET_ALL}"""
    print(banner)


def main():
    parser = argparse.ArgumentParser(
        description="米游社(MiYouShe) 중국서버 자동 출석체크",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
사용 예시:
  python miyoushe_checkin.py              즉시 1회 출석체크
  python miyoushe_checkin.py --schedule   매일 자동 출석 (스케줄러)
  python miyoushe_checkin.py --info       출석 현황 확인
  python miyoushe_checkin.py --guide      쿠키 획득 방법 안내
  python miyoushe_checkin.py --task       Windows 작업 스케줄러 등록 안내
        """
    )
    parser.add_argument("--schedule", "-s", action="store_true", help="매일 자동 출석 스케줄러")
    parser.add_argument("--info", "-i", action="store_true", help="출석 현황 조회")
    parser.add_argument("--guide", "-g", action="store_true", help="쿠키 획득 방법 안내")
    parser.add_argument("--task", "-t", action="store_true", help="Windows 작업 스케줄러 등록 안내")

    args = parser.parse_args()

    print_banner()

    if args.guide:
        print_cookie_guide()
        return

    config = load_config()

    if args.info:
        show_info(config)
    elif args.task:
        register_windows_task(config)
    elif args.schedule:
        run_scheduler(config)
    else:
        run_checkin(config)


if __name__ == "__main__":
    main()
