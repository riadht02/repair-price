"""HD front & back smartphone visual resolver with permanent local disk cache.

Resolves high-resolution studio photos of a phone model (front & back views) once,
caches them locally in `data/device_images/`, and serves them in < 5 ms on all
subsequent counter searches — even offline.

Resolution order (all zero-CAPTCHA):
1. Direct GSMArena HD studio CDN (`fdn2.gsmarena.com/vv/pics/...` & `vv/bigpic/...`)
   using exact model slugs + Samsung/OEM model codes from `frontend/models_catalog.js`.
2. Wikimedia Commons & Wikipedia API (with compliant application User-Agent).
"""

from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

import urllib3

from backend import db
from backend.classifier import normalize_text
from backend.suppliers.connector import USER_AGENT

_IMG_POOL = urllib3.PoolManager(
    num_pools=8,
    maxsize=12,
    retries=urllib3.Retry(total=1, connect=1, read=0, redirect=3, backoff_factor=0.1),
)

_WIKIMEDIA_UA = "StationM-RepairPrice/1.0 (https://www.station-m.net; contact@station-m.net)"
_ALLOWED_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

_CATALOG_INDEX: dict[str, tuple[str, list[str]]] | None = None

_BRAND_PREFIX_MAP: list[tuple[str, str]] = [
    ("iphone", "apple"),
    ("ipad", "apple"),
    ("apple", "apple"),
    ("samsung", "samsung"),
    ("galaxy", "samsung"),
    ("xiaomi", "xiaomi"),
    ("redmi", "xiaomi"),
    ("poco", "xiaomi"),
    ("pixel", "google"),
    ("google", "google"),
    ("honor", "honor"),
    ("huawei", "huawei"),
    ("oppo", "oppo"),
    ("motorola", "motorola"),
    ("moto", "motorola"),
    ("oneplus", "oneplus"),
    ("realme", "realme"),
    ("sony", "sony"),
    ("xperia", "sony"),
    ("nothing", "nothing"),
    ("vivo", "vivo"),
    ("nokia", "nokia"),
]


def _norm_model(text: str) -> str:
    """Normalize model text while preserving '+' as ' plus ' (e.g. S25+ -> s25 plus)."""
    return normalize_text(str(text or "").replace("+", " plus "))


def device_images_dir() -> Path:
    d = db.DATA_DIR / "device_images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_slug(device_model: str) -> str:
    norm = _norm_model(device_model)
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    return slug or "smartphone"


def _load_catalog_index() -> dict[str, tuple[str, list[str]]]:
    """Parse frontend/models_catalog.js once to map normalized models -> (brand, aliases)."""
    global _CATALOG_INDEX
    if _CATALOG_INDEX is not None:
        return _CATALOG_INDEX

    idx: dict[str, tuple[str, list[str]]] = {}
    catalog_path = Path(__file__).resolve().parent.parent / "frontend" / "models_catalog.js"
    if catalog_path.is_file():
        try:
            text = catalog_path.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(
                r'\{\s*brand:\s*"([^"]+)",\s*model:\s*"([^"]+)",\s*aliases:\s*\[([^\]]*)\]\s*\}',
                text,
            ):
                brand = m.group(1).strip().lower()
                model = m.group(2).strip()
                aliases = re.findall(r'"([^"]+)"', m.group(3))
                for key_src in (model, f"{brand} {model}", *aliases):
                    nk = _norm_model(key_src)
                    if nk and nk not in idx:
                        idx[nk] = (brand, aliases)
        except OSError:
            pass

    _CATALOG_INDEX = idx
    return idx


def _http_request(
    method: str,
    url: str,
    *,
    timeout: float = 4.0,
    user_agent: str = USER_AGENT,
    referer: str = "",
) -> tuple[int, str, bytes]:
    headers = {
        "User-Agent": user_agent,
        "Accept": "image/avif,image/webp,image/apng,image/*,application/json,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7",
    }
    if referer:
        headers["Referer"] = referer
    resp = _IMG_POOL.request(
        method,
        url,
        headers=headers,
        timeout=urllib3.Timeout(connect=2.5, read=timeout, total=timeout + 1.0),
    )
    return int(resp.status), str(resp.headers.get("Content-Type", "")), bytes(resp.data)


def _ext_from_content_type(ct: str, url: str) -> str:
    low = (ct or "").lower()
    if "webp" in low:
        return ".webp"
    if "png" in low:
        return ".png"
    if "jpeg" in low or "jpg" in low:
        return ".jpg"
    path_low = urllib.parse.urlparse(url).path.lower()
    for ext in (".webp", ".png", ".jpeg", ".jpg"):
        if path_low.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".jpg"


def _download_image(
    url: str,
    dest_stem: Path,
    *,
    user_agent: str = USER_AGENT,
    referer: str = "",
) -> str:
    try:
        status, ct, data = _http_request("GET", url, timeout=5.0, user_agent=user_agent, referer=referer)
    except Exception:
        return ""
    if status != 200 or len(data) < 2500:
        return ""
    if ct and not any(k in ct.lower() for k in ("image/", "octet-stream")):
        return ""
    ext = _ext_from_content_type(ct, url)
    out_path = dest_stem.with_suffix(ext)
    out_path.write_bytes(data)
    return out_path.name


def _url_exists_image(url: str) -> bool:
    try:
        status, ct, _ = _http_request("HEAD", url, timeout=3.0)
        return status == 200 and ("image/" in ct.lower() or not ct)
    except Exception:
        return False


def _infer_brand_and_codes(display_model: str) -> tuple[str, list[str]]:
    norm = _norm_model(display_model)
    cat = _load_catalog_index()
    brand = ""
    aliases: list[str] = []

    if norm in cat:
        brand, aliases = cat[norm]
    else:
        # Try without leading brand word or with "galaxy "
        for alt in (
            re.sub(r"^(apple|samsung|xiaomi|google|honor|huawei|oppo|motorola|oneplus)\s+", "", norm),
            f"samsung {norm}",
            f"galaxy {norm}",
        ):
            if alt in cat:
                brand, aliases = cat[alt]
                break

    if not brand:
        for tok in norm.split():
            for prefix, b in _BRAND_PREFIX_MAP:
                if tok == prefix:
                    brand = b
                    break
            if brand:
                break

    # Extract Samsung SM-XXXX 4-char codes (e.g. s936b -> sm-s936, a546b -> sm-a546)
    sm_codes: list[str] = []
    for a in aliases:
        m = re.match(r"^(?:sm-)?([a-z]\d{3})[a-z]?$", a.strip().lower())
        if m:
            code = f"sm-{m.group(1)}"
            if code not in sm_codes:
                sm_codes.append(code)
    return brand, sm_codes


def _build_gsmarena_candidates(display_model: str) -> tuple[str, list[str]]:
    brand, sm_codes = _infer_brand_and_codes(display_model)
    norm = _norm_model(display_model)
    # Remove trailing year parentheses like "(2022)"
    norm_clean = re.sub(r"\b20\d{2}\b", "", norm).strip()
    norm_clean = re.sub(r"\s+", " ", norm_clean)

    # Ensure brand prefix is present cleanly once
    base_phrase = norm_clean
    if brand == "samsung" and "galaxy" not in base_phrase and re.match(r"^(?:samsung\s+)?[sazfn]\d", base_phrase):
        base_phrase = re.sub(r"^samsung\s+", "", base_phrase)
        base_phrase = f"samsung galaxy {base_phrase}"
    elif brand and not base_phrase.startswith(brand):
        base_phrase = f"{brand} {base_phrase}"

    base_slug = re.sub(r"[^a-z0-9]+", "-", base_phrase).strip("-")
    no_5g_slug = re.sub(r"-(?:5g|4g)$", "", base_slug)

    stems: list[str] = []

    def _add(s: str) -> None:
        s = re.sub(r"-+", "-", s).strip("-")
        if s and s not in stems:
            stems.append(s)

    # For Samsung S24/S25/A-series with known SM codes, GSMArena often appends -sm-s936 or -5g-sm-s926
    for code in sm_codes:
        _add(f"{no_5g_slug}-{code}")
        _add(f"{no_5g_slug}-5g-{code}")
    _add(base_slug)
    _add(no_5g_slug)
    if not base_slug.endswith(("-5g", "-4g")):
        _add(f"{base_slug}-5g")
        _add(f"{base_slug}-4g")
    # Also try brand-stripped or alternate Samsung Z Flip/Fold spacing (e.g. z-flip6 vs z-flip-6)
    compact_num = re.sub(r"(flip|fold|magic|pixel|note)-(\d+)", r"\1\2", no_5g_slug)
    _add(compact_num)
    if sm_codes:
        _add(f"{compact_num}-{sm_codes[0]}")

    return brand or "apple", stems[:8]


def _resolve_from_gsmarena_cdn(display_model: str, slug: str) -> dict[str, Any] | None:
    """Directly fetch HD studio front & back photos from fdn2.gsmarena.com (zero CAPTCHA)."""
    brand, stems = _build_gsmarena_candidates(display_model)
    if not stems:
        return None

    # Probe primary studio URLs (-1.jpg and -2.jpg) in parallel across candidate stems
    probes: list[tuple[str, str, str]] = []
    for stem in stems:
        probes.append((stem, "1", f"https://fdn2.gsmarena.com/vv/pics/{brand}/{stem}-1.jpg"))
        probes.append((stem, "2", f"https://fdn2.gsmarena.com/vv/pics/{brand}/{stem}-2.jpg"))

    hits_by_stem: dict[str, dict[str, str]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [(stem, tag, url, pool.submit(_url_exists_image, url)) for stem, tag, url in probes]
        for stem, tag, url, fut in futs:
            if fut.result():
                hits_by_stem.setdefault(stem, {})[tag] = url

    # Choose best matching stem in priority order
    chosen_stem = ""
    chosen_urls: list[str] = []
    for stem in stems:
        found = hits_by_stem.get(stem)
        if not found:
            continue
        chosen_stem = stem
        if "1" in found:
            chosen_urls.append(found["1"])
        if "2" in found:
            chosen_urls.append(found["2"])
        # If only -2 matched (e.g. iPhone 13/12 where -1 is -01 or -3), probe -01 & -3 quickly
        if len(chosen_urls) < 2:
            for alt_tag in ("01", "3", "0"):
                alt_url = f"https://fdn2.gsmarena.com/vv/pics/{brand}/{stem}-{alt_tag}.jpg"
                if alt_url not in chosen_urls and _url_exists_image(alt_url):
                    if alt_tag == "01":
                        chosen_urls.insert(0, alt_url)
                    else:
                        chosen_urls.append(alt_url)
                    if len(chosen_urls) >= 2:
                        break
        break

    img_dir = device_images_dir()
    front_file = ""
    back_file = ""
    source_url = ""

    if chosen_urls:
        front_file = _download_image(chosen_urls[0], img_dir / f"{slug}_front")
        if len(chosen_urls) >= 2:
            back_file = _download_image(chosen_urls[1], img_dir / f"{slug}_back")
        source_url = chosen_urls[0]

    # Fallback: direct bigpic studio shot (single combined front+back view)
    if not front_file:
        bigpic_probes = [f"https://fdn2.gsmarena.com/vv/bigpic/{stem}.jpg" for stem in stems]
        with ThreadPoolExecutor(max_workers=6) as pool:
            bfuts = [(u, pool.submit(_url_exists_image, u)) for u in bigpic_probes]
            for u, fut in bfuts:
                if fut.result():
                    front_file = _download_image(u, img_dir / f"{slug}_front")
                    if front_file:
                        source_url = u
                        break

    if not front_file:
        return None

    return {
        "front_file": front_file,
        "back_file": back_file,
        "combined": not bool(back_file),
        "source": "Studio HD (GSMArena)",
        "source_url": source_url or f"https://fdn2.gsmarena.com/vv/pics/{brand}/{chosen_stem}-1.jpg",
    }


def _score_model_match(candidate_name: str, target_norm: str) -> int:
    cand = _norm_model(candidate_name)
    if not cand or not target_norm:
        return -100
    t_tokens = set(target_norm.split())
    c_tokens = set(cand.split())
    for v in ("pro", "max", "plus", "ultra", "mini", "lite", "fe", "air", "se", "fold", "flip"):
        if (v in t_tokens) != (v in c_tokens):
            return -50
    overlap = len(t_tokens & c_tokens)
    extra = len(c_tokens - t_tokens)
    score = overlap * 10 - extra * 2
    if target_norm in cand:
        score += 15
    return score


def _resolve_from_wikimedia(display_model: str, slug: str) -> dict[str, Any] | None:
    """Fallback resolver using Wikimedia Commons API with a Wikimedia-compliant User-Agent."""
    q = urllib.parse.quote_plus(f"{display_model} filetype:bitmap")
    api_url = (
        "https://commons.wikimedia.org/w/api.php"
        f"?action=query&format=json&generator=search&gsrnamespace=6&gsrlimit=8&gsrsearch={q}"
        "&prop=imageinfo&iiprop=url|mime|size&iiurlwidth=900"
    )
    try:
        status, _ct, raw = _http_request("GET", api_url, timeout=4.5, user_agent=_WIKIMEDIA_UA)
    except Exception:
        return None
    if status != 200:
        return None
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None

    pages = (payload.get("query") or {}).get("pages") or {}
    target_norm = _norm_model(display_model)
    front_cand = ""
    back_cand = ""
    generic_cand = ""

    for page in pages.values():
        title = str(page.get("title") or "")
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = str(info.get("mime") or "").lower()
        if not mime.startswith("image/") or "svg" in mime:
            continue
        thumb = str(info.get("thumburl") or info.get("url") or "")
        if not thumb:
            continue
        low_t = _norm_model(title)
        if _score_model_match(title.replace("File:", ""), target_norm) < 5:
            continue
        if any(k in low_t for k in ("back", "rear", "arriere", "dos")):
            if not back_cand:
                back_cand = thumb
        elif any(k in low_t for k in ("front", "avant", "screen")):
            if not front_cand:
                front_cand = thumb
        elif not generic_cand:
            generic_cand = thumb

    chosen_front = front_cand or generic_cand
    chosen_back = back_cand
    if not chosen_front:
        return None

    img_dir = device_images_dir()
    front_file = _download_image(chosen_front, img_dir / f"{slug}_front", user_agent=_WIKIMEDIA_UA)
    back_file = (
        _download_image(chosen_back, img_dir / f"{slug}_back", user_agent=_WIKIMEDIA_UA)
        if chosen_back
        else ""
    )
    if not front_file:
        return None

    return {
        "front_file": front_file,
        "back_file": back_file,
        "combined": not bool(back_file),
        "source": "Wikimedia Commons",
        "source_url": "https://commons.wikimedia.org",
    }


def _format_response(row: dict[str, Any]) -> dict[str, Any]:
    from backend.device_specs import get_device_specs

    img_dir = device_images_dir()
    front_f = row.get("front_file") or ""
    back_f = row.get("back_file") or ""
    front_ok = bool(front_f and (img_dir / front_f).is_file())
    back_ok = bool(back_f and (img_dir / back_f).is_file())
    return {
        "found": front_ok or back_ok,
        "model_key": row["model_key"],
        "display_name": row["display_name"],
        "front_url": f"/api/device-visual/file/{front_f}" if front_ok else "",
        "back_url": f"/api/device-visual/file/{back_f}" if back_ok else "",
        "combined": bool(row.get("combined")) or (front_ok and not back_ok),
        "source": row.get("source") or "",
        "source_url": row.get("source_url") or "",
        "specs": get_device_specs(row["display_name"]),
        "cached": True,
    }


def _sync_resolve_device_visual(device_model: str, force_refresh: bool = False) -> dict[str, Any]:
    from backend.device_specs import get_device_specs
    from backend.model_codes import resolve_model_code

    display_name = device_model.strip()
    resolved_code = resolve_model_code(display_name, allow_fastboot_codename=False)
    if resolved_code and resolved_code.source in {
        "apple_product_type",
        "apple_hardware_model",
        "apple_recovery_cpid",
        "apple_a_number",
        "samsung_sm_code",
        "android_oem_code",
    }:
        display_name = resolved_code.full_name

    slug = model_slug(display_name)

    if not force_refresh:
        cached = db.get_device_visual(slug)
        if cached:
            res = _format_response(cached)
            if res["found"]:
                return res

    # Try direct GSMArena HD studio CDN first (zero CAPTCHA), then Wikimedia Commons
    resolved = _resolve_from_gsmarena_cdn(display_name, slug) or _resolve_from_wikimedia(display_name, slug)
    if resolved:
        saved = db.save_device_visual(
            slug,
            display_name,
            front_file=resolved["front_file"],
            back_file=resolved["back_file"],
            combined=bool(resolved["combined"]),
            source=resolved["source"],
            source_url=resolved["source_url"],
        )
        out = _format_response(saved)
        out["cached"] = False
        return out

    return {
        "found": False,
        "model_key": slug,
        "display_name": display_name,
        "front_url": "",
        "back_url": "",
        "combined": False,
        "source": "",
        "source_url": "",
        "specs": get_device_specs(display_name),
        "cached": False,
    }


async def resolve_device_visual(device_model: str, force_refresh: bool = False) -> dict[str, Any]:
    # Garde-fou : un CDN lent / réseau boutique instable ne doit jamais bloquer le panneau visuel.
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_sync_resolve_device_visual, device_model, force_refresh),
            timeout=10.0,
        )
    except Exception:
        display_name = device_model.strip()
        specs = None
        try:
            from backend.device_specs import get_device_specs

            specs = get_device_specs(display_name)
        except Exception:
            specs = None
        return {
            "found": False,
            "model_key": model_slug(display_name),
            "display_name": display_name,
            "front_url": "",
            "back_url": "",
            "combined": False,
            "source": "",
            "source_url": "",
            "specs": specs,
            "cached": False,
            "timeout": True,
        }


def save_custom_device_photo(
    device_model: str,
    side: str,
    image_data_url: str,
) -> dict[str, Any]:
    """Save a technician-uploaded local photo (front or back) into data/device_images/."""
    slug = model_slug(device_model)
    side_clean = "back" if side == "back" else "front"

    m = re.match(
        r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$",
        image_data_url.strip(),
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        raise ValueError("Format image non supporté (utilisez JPG, PNG ou WebP).")
    fmt = m.group(1).lower()
    ext = ".jpg" if fmt in ("jpeg", "jpg") else f".{fmt}"
    raw = base64.b64decode(m.group(2))
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("Image trop volumineuse (max 8 Mo).")

    img_dir = device_images_dir()
    fname = f"{slug}_{side_clean}_custom{ext}"
    (img_dir / fname).write_bytes(raw)

    existing = db.get_device_visual(slug) or {}
    front_file = fname if side_clean == "front" else str(existing.get("front_file") or "")
    back_file = fname if side_clean == "back" else str(existing.get("back_file") or "")
    saved = db.save_device_visual(
        slug,
        device_model.strip(),
        front_file=front_file,
        back_file=back_file,
        combined=not (bool(front_file) and bool(back_file)),
        source="Photo atelier locale",
        source_url="",
    )
    return _format_response(saved)


def get_cached_image_path(filename: str) -> Path | None:
    """Safely resolve a cached image path inside data/device_images/."""
    safe_name = Path(filename).name
    if safe_name != filename or Path(safe_name).suffix.lower() not in _ALLOWED_IMG_EXTS:
        return None
    p = device_images_dir() / safe_name
    return p if p.is_file() else None
