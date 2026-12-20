"""Explicit, read-only page of playlists belonging to the linked YouTube channel."""
import re

import kickyt
import youtube_policy


def options(data):
    page = data.get("page", "")
    if not isinstance(page, str) or len(page) > 2048 or (page and not page.isprintable()):
        raise ValueError("Liste sayfası geçersiz. Listeleri yenileyin.")
    api = kickyt.youtube_client()
    account = kickyt.youtube_health(yt=api)["account"]
    if page and data.get("account") != account:
        raise ValueError("YouTube kanalı değişti. Listeleri yenileyin.")
    args = dict(part="snippet,status", mine=True, maxResults=50,
                fields="nextPageToken,items(id,snippet(channelId,title),status/privacyStatus)")
    if page:
        args["pageToken"] = page
    try:
        result = api.playlists().list(**args).execute()
    except Exception as error:
        raise (youtube_policy.defer(kickyt.BASE, error) or
               ValueError("Oynatma listeleri alınamadı. YouTube bağlantısını kontrol edin.")) from None
    items = {}
    for item in result.get("items", []):
        snippet = item.get("snippet", {})
        key = item.get("id")
        if (snippet.get("channelId") != account or not isinstance(key, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{10,100}", key)):
            continue
        items[key] = dict(id=key, title=snippet.get("title") or key,
                          privacy=item.get("status", {}).get("privacyStatus"))
    token = result.get("nextPageToken") or ""
    return dict(account=account, lists=list(items.values()), next=token if token != page else "",
                can_add=kickyt._PLAYLIST_SCOPE in (kickyt.read_token().get("scopes") or []))
