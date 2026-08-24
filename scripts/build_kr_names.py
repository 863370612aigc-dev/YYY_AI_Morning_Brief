"""从韩国交易所(KRX)公开名录生成 韩文公司名 -> 品牌名 映射表。

为什么需要这张表：涨跌幅榜每天都会冒出人工对照表没收录的中小盘股，
而机器翻译对纯韩语品牌名会直译成普通名词，错得离谱且无法检索：
    기도산업(Kido Industrial) -> "祈祷业"
    솔브레인홀딩스(Soulbrain)  -> "灵魂脑控股"
    이노메트리(Innometry)      -> "计量学"
KRX 名录里带公司官网，域名就是公司自己认的品牌名，确定性强、不会编造。

结果固化到 config/kr_company_names.json，运行时直接读文件，
不额外发请求、也就不会在盘前时段因为接口抖动出问题。
偶尔重跑本脚本刷新即可（新股上市后会多出条目）。

用法：python scripts/build_kr_names.py
"""

from __future__ import annotations

import sys as _sys

_sys.stdout.reconfigure(encoding="utf-8")  # Windows 控制台默认 GBK，打印韩文会崩

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = PROJECT_ROOT / "config" / "kr_company_names.json"
KRX_URL = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    )
}

# 域名里不能当品牌名的部分
DOMAIN_NOISE = {"www", "co", "kr", "com", "net", "org", "biz", "info", "cn", "jp", "us"}
# 这些泛用域名说明公司没有自建站，取不出品牌
GENERIC_HOSTS = {
    "naver", "daum", "tistory", "blog", "cafe", "modoo", "imweb",
    "wixsite", "cafe24", "godo", "gabia", "hostway", "kakao",
}


def brand_from_homepage(url: str) -> str:
    """从官网域名提取品牌名：http://www.kido.co.kr -> Kido"""
    url = (url or "").strip()
    if not url or url in {"-", "nan"}:
        return ""
    if "://" not in url:
        url = "http://" + url
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return ""
    parts = [p for p in host.split(".") if p and p not in DOMAIN_NOISE]
    if not parts:
        return ""
    brand = parts[0]
    if brand in GENERIC_HOSTS:
        # 用二级名（如 blog.soulbrain.co.kr）再试一次
        rest = [p for p in parts[1:] if p not in GENERIC_HOSTS]
        if not rest:
            return ""
        brand = rest[0]
    if not re.fullmatch(r"[a-z0-9][a-z0-9\-]{1,24}", brand):
        return ""
    brand = brand.replace("-", " ").strip()
    if len(brand) < 2:
        return ""
    # 全大写缩写（kcc、sk、lg）保持大写，其余首字母大写
    return brand.upper() if len(brand) <= 3 else brand.title()


def main() -> int:
    print(f"Fetching KRX listing: {KRX_URL}")
    response = requests.get(KRX_URL, headers=HEADERS, timeout=60)
    response.raise_for_status()
    response.encoding = "euc-kr"

    soup = BeautifulSoup(response.text, "html.parser")
    table = soup.find("table")
    if table is None:
        print("KRX 名录未解析到表格", file=sys.stderr)
        return 1

    rows = table.find_all("tr")
    header = [cell.get_text(strip=True) for cell in rows[0].find_all(["th", "td"])]
    try:
        name_col = header.index("회사명")
        code_col = header.index("종목코드")
        site_col = header.index("홈페이지")
    except ValueError:
        print(f"KRX 表头与预期不符: {header}", file=sys.stderr)
        return 1

    mapping: dict[str, str] = {}
    total = 0
    for row in rows[1:]:
        cells = [cell.get_text(strip=True) for cell in row.find_all("td")]
        if len(cells) <= max(name_col, code_col, site_col):
            continue
        total += 1
        korean = cells[name_col].strip()
        brand = brand_from_homepage(cells[site_col])
        # 名字本身就是拉丁字母的（NHN、SK、KCC）不需要映射
        if korean and brand and re.search(r"[가-힣]", korean):
            mapping[korean] = brand

    payload = {
        "_source": "https://kind.krx.co.kr/corpgeneral/corpList.do",
        "_note": "韩文公司名 -> 官网域名品牌名。由 scripts/build_kr_names.py 生成，请勿手工编辑。",
        "_total_listed": total,
        "names": dict(sorted(mapping.items())),
    }
    OUTPUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"上市公司 {total} 家，解析出品牌名 {len(mapping)} 条 -> {OUTPUT_PATH}")
    for sample in ("기도산업", "솔브레인홀딩스", "이노메트리", "니어스랩", "수젠텍"):
        if sample in mapping:
            print(f"  {sample} -> {mapping[sample]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
