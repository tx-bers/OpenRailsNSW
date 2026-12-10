import time
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app as backend


class RailApiTests(unittest.TestCase):
    def setUp(self):
        backend.app.config.update(TESTING=True)
        self.client = backend.app.test_client()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_path = Path(self.temp_dir.name)

    def test_vehicle_route_preserves_legacy_response_fields(self):
        legacy = {
            "status": "live",
            "message": "old response",
            "updated_at": "2026-12-10T00:00:00+00:00",
            "vehicles": [{
                "id": "vehicle-1",
                "latitude": -33.87,
                "longitude": 151.2,
                "speed": 10,
            }],
        }
        with mock.patch.object(backend, "get_vehicle_data", return_value=legacy):
            response = self.client.get("/api/vehicles")

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["vehicles"], legacy["vehicles"])
        self.assertEqual(result["status"], legacy["status"])
        self.assertEqual(result["updated_at"], legacy["updated_at"])
        self.assertEqual(result["refresh_seconds"], backend.REFRESH_SECONDS)

    def test_fallback_normalizer_keeps_coordinate_and_vehicle_fields(self):
        vehicles = backend._normalise_fallback_vehicles({
            "trains": [{
                "id": "train-7",
                "lat": -33.87,
                "lng": 151.2,
                "speed_kmh": 54,
                "run_number": "4BM4",
            }]
        }, "test-source")

        self.assertEqual(len(vehicles), 1)
        self.assertEqual(vehicles[0]["speed"], 15)
        self.assertEqual(vehicles[0]["latitude"], -33.87)
        self.assertEqual(vehicles[0]["source"], "test-source")
        self.assertTrue(backend._is_freight_vehicle(vehicles[0]))

    def test_geojson_fallback_normalizes_point_features(self):
        vehicles = backend._normalise_fallback_vehicles({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [151.2, -33.87]},
                "properties": {"id": "point-train", "run_number": "612V"},
            }],
        }, "test-source")

        self.assertEqual(vehicles[0]["longitude"], 151.2)
        self.assertEqual(vehicles[0]["latitude"], -33.87)

    def test_vehicle_enrichment_computes_speed_and_passenger_class(self):
        now = int(time.time())
        vehicle = {
            "id": "vehicle-1",
            "run_number": "612V",
            "route_id": "T1",
            "route_name": "T1",
            "latitude": -33.87,
            "longitude": 151.2,
            "timestamp": now,
            "speed": 10,
        }
        with (
            mock.patch.object(backend, "_vehicle_last_seen", {}),
            mock.patch.object(backend, "_record_vehicle_history"),
            mock.patch.object(backend, "trip_schedules", {}),
        ):
            result = backend._enrich_vehicle_data([vehicle], now)[0]

        self.assertEqual(result["speed_kmh"], 36.0)
        self.assertEqual(result["speed_source"], "gtfs-realtime")
        self.assertFalse(result["stale"])
        self.assertFalse(result["is_freight"])
        self.assertEqual(result["category"], "passenger")

    def test_depot_predictions_are_available_without_a_timetable_trip(self):
        vehicle = {
            "id": "vehicle-1",
            "latitude": -33.858,
            "longitude": 151.06,
            "bearing": 90,
            "speed_kmh": 36,
        }
        with (
            mock.patch.object(backend, "trip_schedules", {}),
            mock.patch.object(backend, "stop_lookup", {}),
            mock.patch.object(backend, "stop_to_station", {}),
            mock.patch.object(backend, "station_lookup", {}),
            mock.patch.object(backend, "platform_labels", {}),
        ):
            predictions = backend._predicted_passes(vehicle, int(time.time()))

        self.assertIn(
            "Flemington Maintenance Centre",
            {prediction["name"] for prediction in predictions},
        )

    def test_disappeared_vehicle_is_retained_and_marked_stale(self):
        now = int(time.time())
        previous = {
            "id": "vehicle-1",
            "run_number": "612V",
            "latitude": -33.87,
            "longitude": 151.2,
            "timestamp": now - 300,
            "is_freight": False,
        }
        with (
            mock.patch.object(backend, "_vehicle_last_seen", {
                "612V": {
                    "timestamp": now - 300,
                    "latitude": -33.87,
                    "longitude": 151.2,
                    "vehicle": previous,
                }
            }),
            mock.patch.object(backend, "_record_vehicle_history"),
        ):
            vehicles = backend._enrich_vehicle_data([], now)

        self.assertEqual(len(vehicles), 1)
        self.assertTrue(vehicles[0]["stale"])
        self.assertEqual(vehicles[0]["stale_seconds"], 300)

    def test_station_history_uses_station_loading_response(self):
        with mock.patch.object(
            backend, "_stations_unavailable",
            return_value=({"status": "loading"}, 503),
        ):
            response = self.client.get("/api/history/station/central")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["status"], "loading")

    def test_station_detail_ignores_invalid_nested_amenity_values(self):
        station = {
            "id": "station-1",
            "name": "Example Station",
            "latitude": -33.87,
            "longitude": 151.2,
            "wheelchair": True,
            "platforms": [],
        }
        with (
            mock.patch.object(backend, "_stations_unavailable", return_value=None),
            mock.patch.object(backend, "station_lookup", {"station-1": station}),
            mock.patch.object(backend, "get_arrivals_state", return_value={
                "by_station": {}, "passing_by_station": {}, "error": None,
                "updated_at": None,
            }),
            mock.patch.object(backend, "get_alerts_state", return_value={
                "alerts": [], "error": None, "updated_at": None,
            }),
            mock.patch.object(backend, "lines_for_station", return_value=[]),
            mock.patch.object(backend, "alerts_for_station", return_value=[]),
            mock.patch.object(backend, "_station_amenities", return_value={
                "accessibility": ["invalid"], "amenities": ["invalid"],
            }),
        ):
            response = self.client.get("/api/stations/station-1")

        self.assertEqual(response.status_code, 200)
        station_response = response.get_json()["station"]
        self.assertEqual(station_response["accessibility"]["platforms"], [])
        self.assertEqual(station_response["amenities"], {})

    def test_sync_requires_long_token_and_round_trips_profile(self):
        backend._sync_request_times.clear()
        token = "random-test-token-" + ("x" * 40)
        data = {
            "favourite_sets": ["XPT"],
            "bookmarked_stations": ["Central"],
            "bookmarked_spots": ["42"],
            "theme_settings": {"accent": "#123456"},
        }
        with mock.patch.object(backend, "SYNC_DB", self.temp_path / "sync.db"):
            unauthorized = self.client.post(
                "/api/sync", json={"token": "short", "data": data}
            )
            saved = self.client.post(
                "/api/sync", json={"token": token, "data": data}
            )
            loaded = self.client.get(
                "/api/sync",
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.get_json()["data"], data)

    def test_sync_rejects_unexpected_top_level_keys(self):
        token = "random-test-token-" + ("y" * 40)
        with mock.patch.object(backend, "SYNC_DB", self.temp_path / "sync.db"):
            response = self.client.post(
                "/api/sync",
                json={"token": token, "data": {"admin": True}},
            )
        self.assertEqual(response.status_code, 400)

    def test_spots_validate_and_persist(self):
        backend._spot_submission_times.clear()
        with mock.patch.object(backend, "SYNC_DB", self.temp_path / "sync.db"):
            invalid = self.client.post("/api/spots", json={
                "name": "Bad spot",
                "latitude": 120,
                "longitude": 151,
            })
            created = self.client.post("/api/spots", json={
                "name": "Platform viewpoint",
                "latitude": -33.87,
                "longitude": 151.2,
                "notes": "Public area",
                "photo_url": "https://example.org/view.jpg",
            })
            listed = self.client.get("/api/spots")

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.get_json()["spots"][0]["name"], "Platform viewpoint")

    def test_corridors_are_geojson_and_include_depot_route_features(self):
        response = self.client.get("/api/corridors")

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["type"], "FeatureCollection")
        kinds = {feature["properties"]["kind"] for feature in data["features"]}
        self.assertIn("maintenance_centre", kinds)
        self.assertIn("predicted_freight_route", kinds)

if __name__ == "__main__":
    unittest.main()
