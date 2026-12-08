"""Read-only structural diagnostics for raw YouTube Music artist responses.

Prints section names and navigation-field presence only. It never emits the
raw response, credentials, cookies, track metadata, or production state.
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from artists import ARTISTAS
from ytmusicapi import YTMusic


def _walk(value: Any, path: str = "$"):
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from _walk(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk(child, f"{path}[{index}]")


def _text(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    runs = value.get("runs")
    if isinstance(runs, list):
        parts = [str(run.get("text", "")) for run in runs if isinstance(run, dict)]
        return "".join(parts) or None
    return value.get("simpleText") if isinstance(value.get("simpleText"), str) else None


def _endpoint_summary(section: dict[str, Any], section_path: str) -> list[dict[str, Any]]:
    found = []
    for path, node in _walk(section, section_path):
        endpoint = node.get("browseEndpoint")
        if isinstance(endpoint, dict):
            found.append({
                "path": path,
                "browse_id_present": bool(endpoint.get("browseId")),
                "browse_id_prefix": str(endpoint.get("browseId", ""))[:8] or None,
                "params_present": bool(endpoint.get("params")),
                "endpoint_keys": sorted(endpoint.keys()),
            })
    return found


def summarize_response(response: dict[str, Any]) -> dict[str, Any]:
    sections = []
    for path, node in _walk(response):
        renderer_name = next(
            (key for key in node if key.endswith("ShelfRenderer")),
            None,
        )
        if not renderer_name:
            continue
        renderer = node[renderer_name]
        if not isinstance(renderer, dict):
            continue

        header = renderer.get("header") or {}
        basic_header = header.get("musicCarouselShelfBasicHeaderRenderer") or {}
        title_obj = basic_header.get("title") or {}
        title = _text(title_obj) or _text(basic_header.get("strapline"))
        contents = renderer.get("contents") or []
        more_button = renderer.get("moreContentButton")
        sections.append({
            "path": path,
            "renderer": renderer_name,
            "title": title,
            "contents_count": len(contents) if isinstance(contents, list) else None,
            "title_has_navigation_endpoint": any(
                isinstance(run, dict) and isinstance(run.get("navigationEndpoint"), dict)
                for run in (title_obj.get("runs") or [])
            ),
            "browse_endpoints": _endpoint_summary(renderer, path),
            "more_content_button_keys": sorted(more_button.keys()) if isinstance(more_button, dict) else [],
            "sample_content_renderer_keys": [
                sorted(item.keys()) for item in contents[:3] if isinstance(item, dict)
            ] if isinstance(contents, list) else [],
        })

    return {"sections": sections, "section_count": len(sections)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artist", required=True)
    args = parser.parse_args()

    matches = [
        artist for artist in ARTISTAS
        if str(artist.get("nombre", "")).casefold() == args.artist.casefold()
    ]
    if len(matches) != 1:
        raise SystemExit(f"Se esperaba un artista configurado único; coincidencias: {len(matches)}")

    artist = matches[0]
    channel_ids = list(artist.get("channel_ids") or [])
    if artist.get("channel_id"):
        channel_ids.insert(0, artist["channel_id"])
    channel_ids = list(dict.fromkeys(channel_ids))
    if not channel_ids:
        raise SystemExit("El artista no tiene canales de YouTube Music configurados.")

    ytmusic = YTMusic()
    report = {"artist": artist["nombre"], "mode": "read_only_structure_only", "channels": []}
    for channel_id in channel_ids:
        try:
            response = ytmusic._send_request("browse", {"browseId": channel_id})
            summary = summarize_response(response)
            report["channels"].append({
                "channel_id": channel_id,
                "status": "ok",
                **summary,
            })
        except Exception as error:
            report["channels"].append({
                "channel_id": channel_id,
                "status": "error",
                "error_type": type(error).__name__,
                "error": str(error)[:300],
            })

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if any(channel["status"] != "ok" for channel in report["channels"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
