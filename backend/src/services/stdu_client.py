from __future__ import annotations

from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from ..core.crypto import encrypt_password

class STDUClient:
    """石家庄铁道大学教务/学工系统请求客户端"""

    LOGIN_URL = (
        "https://cas.stdu.edu.cn/cas/login?service=https%3A%2F%2Fwebproxy.stdu.edu.cn"
        "%2Fwengine-auth%2Flogin%3Fcas_login%3Dtrue"
    )
    PUB_KEY_URL = "https://cas.stdu.edu.cn/cas/v2/getPubKey"
    JW_SSO_URL = "https://jw.stdu.edu.cn/sso/zfiotlogin"
    GRADE_URL = "https://jw.stdu.edu.cn/cjcx/cjcx_cxDgXscj.html"
    GRADE_PAGE_URL = "https://jw.stdu.edu.cn/cjcx/cjcx_cxDgXscj.html?gnmkdm=N305005&layout=default"
    GRADE_QUERY_URL = "https://jw.stdu.edu.cn/cjcx/cjcx_cxXsgrcj.html?doType=query"
    SCHEDULE_URL = "https://jw.stdu.edu.cn/kbcx/xskbcx_cxXskbcxIndex.html"
    SCHEDULE_PAGE_URL = "https://jw.stdu.edu.cn/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151"
    SCHEDULE_QUERY_URL = "https://jw.stdu.edu.cn/kbcx/xskbcx_cxXsgrkb.html"

    def __init__(self, username: str, password: str):
        self.username = username
        self.password = password
        self.session = requests.Session()
        # 伪装浏览器，防止被拦截
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })
        self.is_logged_in = False

    def login(self) -> bool:
        """执行完整的 CAS 登录并穿透 WebVPN"""
        try:
            res = self.session.get(self.LOGIN_URL, timeout=20)
            soup = BeautifulSoup(res.text, 'html.parser')

            execution_input = soup.find('input', {'name': 'execution'})
            if not execution_input:
                return False
            execution = execution_input['value']

            form = soup.find('form', {'id': 'fm1'})
            action = (form.get('action') if form else '') or ''
            if action.startswith('http://') or action.startswith('https://'):
                post_url = action
            elif action.startswith('/'):
                post_url = f"https://cas.stdu.edu.cn{action}"
            elif action:
                post_url = f"https://cas.stdu.edu.cn/cas/{action.lstrip('./')}"
            else:
                post_url = self.LOGIN_URL

            pub_res = self.session.get(self.PUB_KEY_URL, timeout=20).json()
            modulus = pub_res.get("modulus")
            exponent = pub_res.get("exponent")
            if not modulus or not exponent:
                return False

            encrypted_pwd = encrypt_password(self.password, modulus, exponent)

            login_data = {
                'username': self.username,
                'password': encrypted_pwd,
                'authcode': '',
                'execution': execution,
                '_eventId': 'submit',
                'cjgzsType': 'true'
            }

            post_res = self.session.post(
                post_url,
                data=login_data,
                allow_redirects=True,
                timeout=20,
            )

            soup2 = BeautifulSoup(post_res.text, "html.parser")
            err = soup2.find(id="errormsg")
            if err and err.get_text(" ", strip=True):
                return False

            if "认证成功" in post_res.text or "webproxy.stdu.edu.cn" in post_res.url:
                if self._bootstrap_jw_session():
                    self.is_logged_in = True
                    return True
            return False

        except Exception:
            return False

    def _bootstrap_jw_session(self) -> bool:
        """在 CAS/WebVPN 成功后，再走一次教务系统自己的 SSO 落地入口。"""
        try:
            response = self.session.get(self.JW_SSO_URL, timeout=20, allow_redirects=True)
            if "xtgl/index_initMenu.html" in response.url:
                return True
            if "教学管理信息服务平台" in response.text and "index_initMenu.html" in response.text:
                return True
            return False
        except Exception:
            return False

    def ensure_login(self) -> None:
        if self.is_logged_in:
            return
        if not self.login():
            raise RuntimeError("STDU login failed")

    def get_all_grades(self) -> list[dict]:
        self.ensure_login()
        payload = self._build_grade_query_payload()
        response = self.session.post(self.GRADE_QUERY_URL, data=payload, timeout=20)
        response.raise_for_status()
        data = response.json()
        return self._parse_grade_items(data.get("items") or [])

    def get_today_tomorrow_schedule(self, timezone: str = "Asia/Shanghai") -> list[dict]:
        self.ensure_login()
        now = datetime.now(ZoneInfo(timezone))
        target_dates = {
            now.date().isoformat(),
            (now.date() + timedelta(days=1)).isoformat(),
        }

        payloads = self._build_schedule_query_payloads()
        best_regular: list[dict] = []
        best_special: list[dict] = []

        for payload in payloads:
            response = self.session.post(self.SCHEDULE_QUERY_URL, data=payload, timeout=20)
            response.raise_for_status()
            data = response.json()

            regular_items = self._parse_schedule_items(data.get("kbList") or [])
            regular_matches = self._filter_schedule_by_dates(regular_items, target_dates)
            if regular_matches:
                return regular_matches
            if regular_items and len(regular_items) > len(best_regular):
                best_regular = regular_items

            special_items = self._parse_special_schedule_items(data)
            special_matches = self._filter_schedule_by_dates(special_items, target_dates)
            if special_matches and not best_special:
                best_special = special_matches
            elif not best_special and special_items:
                best_special = special_items[:10]

        if best_special:
            return best_special[:10]
        if best_regular:
            return best_regular[:10]
        return []

    def _parse_grade_page(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        tables = soup.find_all("table")
        for table in tables:
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            headers = [cell.get_text(" ", strip=True) for cell in rows[0].find_all(["th", "td"])]
            if not headers or not any("成绩" in h or "课程" in h for h in headers):
                continue
            items: list[dict] = []
            for row in rows[1:]:
                cells = [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
                if not cells or all(not cell for cell in cells):
                    continue
                raw = {headers[idx] if idx < len(headers) else f"col_{idx}": value for idx, value in enumerate(cells)}
                item = {
                    "course_name": self._pick(raw, ["课程名称", "课程名"]),
                    "term": self._pick(raw, ["学年学期", "学期"]),
                    "score": self._pick(raw, ["成绩", "最终成绩", "总评成绩"]),
                    "credit": self._pick(raw, ["学分"]),
                    "grade_point": self._pick(raw, ["绩点"]),
                    "raw": raw,
                }
                if item["course_name"]:
                    items.append(item)
            if items:
                return items
        return []

    def _build_grade_query_payload(self) -> dict[str, str]:
        response = self.session.get(self.GRADE_PAGE_URL, timeout=20)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        form = soup.find("form", {"id": "searchForm"})
        if not form:
            raise RuntimeError("grade search form not found")

        payload: dict[str, str] = {}
        for input_tag in form.find_all("input"):
            name = input_tag.get("name")
            if not name:
                continue
            payload[name] = input_tag.get("value", "")

        payload["xnm"] = self._selected_option_value(soup, "xnm")
        payload["xqm"] = self._selected_option_value(soup, "xqm")
        payload["kcbj"] = self._selected_option_value(soup, "kcbjdm_cx")
        return payload

    def _parse_grade_items(self, items: list[dict]) -> list[dict]:
        results: list[dict] = []
        for raw in items:
            item = {
                "course_name": raw.get("kcmc", "") or "",
                "term": self._compose_term(raw),
                "score": raw.get("cj", "") or raw.get("bfzcj", "") or "",
                "credit": str(raw.get("xf", "") or ""),
                "grade_point": str(raw.get("jd", "") or ""),
                "raw": raw,
            }
            if item["course_name"]:
                results.append(item)
        return results

    @staticmethod
    def _selected_option_value(soup: BeautifulSoup, element_id: str) -> str:
        select = soup.find(id=element_id)
        if not select:
            return ""
        selected = select.find("option", selected=True)
        if selected is not None:
            return selected.get("value", "")
        first = select.find("option")
        if first is not None:
            return first.get("value", "")
        return ""

    @staticmethod
    def _all_option_values(soup: BeautifulSoup, element_id: str) -> list[str]:
        select = soup.find(id=element_id)
        if not select:
            return []
        values: list[str] = []
        for option in select.find_all("option"):
            value = option.get("value", "")
            if value:
                values.append(value)
        return values

    @staticmethod
    def _compose_term(raw: dict) -> str:
        xn = raw.get("xnmmc") or raw.get("xnm") or ""
        xq = raw.get("xqmmc") or raw.get("xqm") or ""
        return f"{xn} {xq}".strip()

    def _parse_schedule_page(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text("\n", strip=True)
        weekday_map = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        items: list[dict] = []

        tables = soup.find_all("table")
        for table in tables:
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            header_cells = [cell.get_text(" ", strip=True) for cell in rows[0].find_all(["th", "td"])]
            if not header_cells or not any(day in "".join(header_cells) for day in weekday_map):
                continue

            for row in rows[1:]:
                cells = row.find_all(["th", "td"])
                if len(cells) < 2:
                    continue
                section = cells[0].get_text(" ", strip=True)
                for idx, cell in enumerate(cells[1:8], start=0):
                    cell_text = cell.get_text("\n", strip=True)
                    if not cell_text:
                        continue
                    parts = [part.strip() for part in cell_text.split("\n") if part.strip()]
                    items.append(
                        {
                            "course_name": parts[0],
                            "weekday": weekday_map[idx],
                            "day_label": "",
                            "section": section,
                            "teacher": parts[1] if len(parts) > 1 else "",
                            "location": parts[2] if len(parts) > 2 else "",
                            "weeks": parts[3] if len(parts) > 3 else "",
                            "raw": {"parts": parts},
                        }
                    )
            if items:
                return items

        pattern = re.compile(
            r"(?P<course>[\u4e00-\u9fa5A-Za-z0-9《》()（）\-\s]{2,})\s+"
            r"(?P<weekday>周[一二三四五六日])\s*"
            r"(?P<section>第?\d+(?:-\d+)?节)",
        )
        for match in pattern.finditer(text):
            items.append(
                {
                    "course_name": re.sub(r"\s+", " ", match.group("course")).strip(),
                    "weekday": match.group("weekday"),
                    "day_label": "",
                    "section": match.group("section"),
                    "teacher": "",
                    "location": "",
                    "weeks": "",
                    "raw": {},
                }
            )
        return items

    def _build_schedule_query_payload(self) -> dict[str, str]:
        return self._build_schedule_query_payloads()[0]

    def _build_schedule_query_payloads(self) -> list[dict[str, str]]:
        response = self.session.get(self.SCHEDULE_PAGE_URL, timeout=20)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        xnm = self._selected_option_value(soup, "xnm")
        selected_xqm = self._selected_option_value(soup, "xqm")
        xqm_values = self._all_option_values(soup, "xqm")
        ordered_xqm_values: list[str] = []
        for value in [selected_xqm, *xqm_values]:
            if value and value not in ordered_xqm_values:
                ordered_xqm_values.append(value)

        payloads: list[dict[str, str]] = []
        for xqm in ordered_xqm_values:
            payloads.append(
                {
                    "xnm": xnm,
                    "xqm": xqm,
                    "kzlx": "ck",
                    "xsdm": "",
                    "kclbdm": "",
                    "kclxdm": "",
                }
            )
        return payloads

    def _parse_schedule_items(self, items: list[dict]) -> list[dict]:
        weekday_map = {
            "1": "周一",
            "2": "周二",
            "3": "周三",
            "4": "周四",
            "5": "周五",
            "6": "周六",
            "7": "周日",
            1: "周一",
            2: "周二",
            3: "周三",
            4: "周四",
            5: "周五",
            6: "周六",
            7: "周日",
        }
        results: list[dict] = []
        for raw in items:
            weekday = weekday_map.get(raw.get("xqj"), str(raw.get("xqj") or ""))
            item = {
                "course_name": raw.get("kcmc", "") or "",
                "weekday": weekday,
                "day_label": "",
                "class_date": self._extract_class_date(raw),
                "section": self._format_section(raw),
                "teacher": raw.get("xm", "") or raw.get("jsxm", "") or "",
                "location": raw.get("cdmc", "") or raw.get("cd", "") or "",
                "weeks": raw.get("zcd", "") or raw.get("jxbzc", "") or "",
                "raw": raw,
            }
            if item["course_name"] and item["weekday"]:
                results.append(item)
        return results

    def _parse_special_schedule_items(self, payload: dict) -> list[dict]:
        results: list[dict] = []
        for raw in (payload.get("sjkList") or []):
            name = raw.get("kcmc", "") or raw.get("sjkcgs", "") or raw.get("qtkcgs", "") or ""
            weeks = raw.get("qsjsz", "") or ""
            teacher = raw.get("jsxm", "") or ""
            location = raw.get("xqmc", "") or ""
            results.append(
                {
                    "course_name": name,
                    "weekday": "特殊安排",
                    "day_label": "",
                    "class_date": self._extract_class_date(raw),
                    "section": weeks or "实践课",
                    "teacher": teacher,
                    "location": location,
                    "weeks": weeks,
                    "raw": {**raw, "special_schedule": True},
                }
            )
        for raw in (payload.get("jxhjkcList") or []):
            name = raw.get("kcmc", "") or raw.get("jxhjkcgs", "") or ""
            if not name:
                continue
            results.append(
                {
                    "course_name": name,
                    "weekday": "特殊安排",
                    "day_label": "",
                    "class_date": self._extract_class_date(raw),
                    "section": raw.get("qsjsz", "") or "教学环节",
                    "teacher": raw.get("jsxm", "") or "",
                    "location": raw.get("xqmc", "") or "",
                    "weeks": raw.get("qsjsz", "") or "",
                    "raw": {**raw, "special_schedule": True},
                }
            )
        return results

    @staticmethod
    def _format_section(raw: dict) -> str:
        jcs = raw.get("jcs") or raw.get("jc") or ""
        if not jcs:
            return ""
        return f"第{jcs}节"

    @staticmethod
    def _extract_class_date(raw: dict) -> str:
        value = str(raw.get("dateDigitSeparator") or "").strip()
        if not value:
            return ""
        parts = [part.strip() for part in value.split("-")]
        if len(parts) != 3 or not all(parts):
            return value
        try:
            year, month, day = (int(part) for part in parts)
            return f"{year:04d}-{month:02d}-{day:02d}"
        except ValueError:
            return value

    @staticmethod
    def _filter_schedule_by_dates(items: list[dict], target_dates: set[str]) -> list[dict]:
        filtered = [item for item in items if item.get("class_date") in target_dates]
        return sorted(
            filtered,
            key=lambda item: (
                item.get("class_date", ""),
                item.get("section", ""),
                item.get("course_name", ""),
            ),
        )

    @staticmethod
    def _pick(payload: dict, keys: list[str]) -> str:
        for key in keys:
            if payload.get(key):
                return payload[key]
        return ""

    @staticmethod
    def _weekday_label(weekday: int) -> str:
        return ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][weekday]

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2:
        client = STDUClient(sys.argv[1], sys.argv[2])
        print(client.login())
    else:
        print("Usage: python stdu_client.py <username> <password>")
