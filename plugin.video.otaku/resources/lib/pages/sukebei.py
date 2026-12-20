"""Sukebei (adult Nyaa) torrent provider.

Sukebei runs the same software as Nyaa, so searching, filtering, debrid cache checks and
de-duplication are inherited. Only the site, category and provider name differ.
"""
from resources.lib.pages import nyaa


class Sources(nyaa.Sources):
    _BASE_URL = 'https://sukebei.nyaa.si/'
    _CATEGORY = '1_1'  # Art - Anime (Nyaa's 1_0 / 1_2 mean all art / doujinshi here)

    def process_nyaa_episodes(self, url, params, *args, **kwargs):
        return super().process_nyaa_episodes(url, dict(params, c=self._CATEGORY), *args, **kwargs)

    def process_nyaa_movie(self, url, params, *args, **kwargs):
        return super().process_nyaa_movie(url, dict(params, c=self._CATEGORY), *args, **kwargs)

    @staticmethod
    def parse_nyaa_view(res, episode, cached=True):
        source = nyaa.Sources.parse_nyaa_view(res, episode, cached)
        source['provider'] = 'sukebei'
        return source
