import unittest

from deezer_global_discovery import (
    buscar_lanzamientos_globales,
    variantes_busqueda,
    _consulta_busqueda,
)


class GlobalDeezerDiscoveryTests(unittest.TestCase):
    def artist(self, name="Artista Uno", deezer_id="123"):
        return {"nombre": name, "deezer_id": deezer_id}

    def track(self, track_id="10", artist_id="123", artist_name="Artista Uno",
              release_date="2026-12-01", isrc="ISRC0001"):
        return {
            "id": int(track_id),
            "title": "Tema nuevo",
            "link": f"https://www.deezer.com/track/{track_id}",
            "isrc": isrc,
            "release_date": release_date,
            "duration": 180,
            "artist": {"id": int(artist_id), "name": artist_name},
            "contributors": [
                {"id": int(artist_id), "name": artist_name, "role": "Main"}
            ],
            "album": {
                "id": 900,
                "title": "Single",
                "record_type": "single",
                "release_date": release_date,
                "cover_xl": "https://example.test/cover.jpg",
            },
        }

    def getter_for(self, results, details):
        def getter(endpoint, params=None):
            if endpoint == "/search":
                return {"data": results, "next": None}
            if endpoint.startswith("/track/"):
                track_id = endpoint.rsplit("/", 1)[-1]
                return details[track_id]
            raise AssertionError(f"Unexpected endpoint: {endpoint}")
        return getter

    def test_search_variants_include_conservative_duo_forms(self):
        variants = variantes_busqueda("Charly & Johayron")
        self.assertEqual(
            variants,
            ["Charly & Johayron", "Charly y Johayron", "Charly and Johayron"],
        )

    def test_accepts_candidate_only_after_artist_id_and_shared_policy_validation(self):
        summary = {"id": 10, "title": "Tema nuevo", "isrc": "ISRC0001"}
        result = buscar_lanzamientos_globales(
            [self.artist()],
            get_json=self.getter_for([summary], {"10": self.track()}),
            current_year=2026,
        )
        self.assertEqual(len(result["candidates"]), 1)
        candidate = result["candidates"][0]
        self.assertEqual(candidate["id"], "deezer:10")
        self.assertTrue(candidate["verificacion_capa_2"]["artist_id_confirmed"])
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["errors"], [])

    def test_wrong_artist_id_is_retained_for_review_not_accepted(self):
        summary = {"id": 11, "title": "Colaboración"}
        detail = self.track("11", artist_id="999", artist_name="Artista Uno")
        result = buscar_lanzamientos_globales(
            [self.artist()],
            get_json=self.getter_for([summary], {"11": detail}),
            current_year=2026,
        )
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["pending"][0]["motivo"],
                         "artist_id_not_confirmed_in_credits")

    def test_artist_without_deezer_id_is_never_auto_accepted(self):
        summary = {"id": 12, "title": "Tema"}
        detail = self.track("12")
        result = buscar_lanzamientos_globales(
            [self.artist(deezer_id=None)],
            get_json=self.getter_for([summary], {"12": detail}),
            current_year=2026,
        )
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["pending"][0]["motivo"], "artist_deezer_id_missing")

    def test_duplicate_isrc_is_supplementary_deduplication_key(self):
        summaries = [
            {"id": 20, "title": "Tema A"},
            {"id": 21, "title": "Tema B"},
        ]
        details = {
            "20": self.track("20", isrc="USABC2600001"),
            "21": self.track("21", isrc="USABC2600001"),
        }
        result = buscar_lanzamientos_globales(
            [self.artist()],
            get_json=self.getter_for(summaries, details),
            current_year=2026,
        )
        self.assertEqual([x["id"] for x in result["candidates"]], ["deezer:20"])
        self.assertEqual(result["excluded"][0]["motivo"], "duplicate_isrc")
        self.assertEqual(result["excluded"][0]["duplicate_of"], "20")

    def test_search_error_is_reported_without_failing_other_artists(self):
        def getter(endpoint, params=None):
            if params and 'Artista Uno' in params.get("q", ""):
                raise TimeoutError("temporary")
            return {"data": [], "next": None}

        result = buscar_lanzamientos_globales(
            [self.artist(), self.artist("Artista Dos", "456")],
            get_json=getter,
            current_year=2026,
        )
        self.assertEqual(result["stats"]["errors"], 1)
        self.assertEqual(result["stats"]["artists_scanned"], 2)

    def test_deduplicates_same_deezer_track_returned_by_multiple_queries(self):
        artist = self.artist("Charly & Johayron")
        summary = {"id": 30, "title": "Tema"}
        detail = self.track("30", artist_name="Charly & Johayron")
        calls = {"search": 0}

        def getter(endpoint, params=None):
            if endpoint == "/search":
                calls["search"] += 1
                return {"data": [summary], "next": None}
            if endpoint == "/track/30":
                return detail
            raise AssertionError(endpoint)

        result = buscar_lanzamientos_globales(
            [artist], get_json=getter, current_year=2026
        )
        self.assertEqual(calls["search"], 3)
        self.assertEqual(len(result["candidates"]), 1)


    def test_unknown_deezer_date_is_pending_and_never_accepted(self):
        summary = {"id": 40, "title": "Fecha sin verificar"}
        detail = self.track("40", release_date="")
        detail["album"]["release_date"] = ""
        result = buscar_lanzamientos_globales(
            [self.artist()],
            get_json=self.getter_for([summary], {"40": detail}),
            current_year=2026,
        )
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["pending"][0]["motivo"],
                         "fecha_desconocida_o_invalida")

    def test_previous_year_release_is_excluded_by_deezer_date(self):
        summary = {"id": 41, "title": "Lanzamiento anterior"}
        detail = self.track("41", release_date="2025-12-31")
        result = buscar_lanzamientos_globales(
            [self.artist()],
            get_json=self.getter_for([summary], {"41": detail}),
            current_year=2026,
        )
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["excluded"][0]["motivo"],
                         "lanzamiento_de_anio_anterior")


    def test_unrelated_search_hit_is_excluded_instead_of_pending(self):
        summary = {"id": 13, "title": "El Artista"}
        detail = self.track("13", artist_id="999", artist_name="Un artista distinto")
        result = buscar_lanzamientos_globales(
            [self.artist("El Taiger", "123")],
            get_json=self.getter_for([summary], {"13": detail}),
            current_year=2026,
        )
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["excluded"][0]["motivo"],
                         "search_match_not_in_main_credits")


    def test_split_duo_names_remain_pending_when_artist_id_differs(self):
        summary = {"id": 14, "title": "Tema en colaboración"}
        detail = self.track("14", artist_id="999", artist_name="Mauro")
        detail["contributors"] = [
            {"id": 999, "name": "Mauro", "role": "Main"},
            {"id": 998, "name": "El Pitu", "role": "Main"},
        ]
        result = buscar_lanzamientos_globales(
            [self.artist("Mauro y El Pitu", "123")],
            get_json=self.getter_for([summary], {"14": detail}),
            current_year=2026,
        )
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["excluded"], [])
        self.assertEqual(result["pending"][0]["motivo"],
                         "artist_id_not_confirmed_in_credits")


    def test_artist_article_may_be_omitted_in_credit_name_without_false_exclusion(self):
        summary = {"id": 15, "title": "Tema"}
        detail = self.track("15", artist_id="999", artist_name="Taiger")
        result = buscar_lanzamientos_globales(
            [self.artist("El Taiger", "123")],
            get_json=self.getter_for([summary], {"15": detail}),
            current_year=2026,
        )
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["excluded"], [])
        self.assertEqual(result["pending"][0]["motivo"],
                         "artist_id_not_confirmed_in_credits")

    def test_pagination_reports_when_page_limit_truncates_results(self):
        calls = []
        def getter(endpoint, params=None):
            calls.append(params["index"])
            return {"data": [{"id": index} for index in range(25)], "next": "next"}
        diagnostics = {}
        results = _consulta_busqueda(
            'artist:"Artista Uno"', getter, limit=25, max_pages=2,
            diagnostics=diagnostics,
        )
        self.assertEqual(len(results), 50)
        self.assertEqual(calls, [0, 25])
        self.assertTrue(diagnostics["saturated"])
        self.assertEqual(diagnostics["stop_reason"], "page_limit_reached")

    def test_shared_collaboration_is_preserved_for_each_monitored_artist(self):
        artists = [
            self.artist("Artista Uno", "123"),
            self.artist("Artista Dos", "456"),
        ]
        summary = {"id": 50, "title": "Colaboración"}
        detail = self.track("50", artist_id="123", artist_name="Artista Uno")
        detail["contributors"].append(
            {"id": 456, "name": "Artista Dos", "role": "Main"}
        )

        def getter(endpoint, params=None):
            if endpoint == "/search":
                return {"data": [summary], "next": None}
            if endpoint == "/track/50":
                return detail
            raise AssertionError(endpoint)

        result = buscar_lanzamientos_globales(
            artists, get_json=getter, current_year=2026
        )
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(
            {item["artista_monitorizado"] for item in result["candidates"]},
            {"Artista Uno", "Artista Dos"},
        )

if __name__ == "__main__":
    unittest.main()
