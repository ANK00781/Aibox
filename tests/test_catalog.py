import unittest

from app import catalog
from app.registry import Registry


class CatalogTests(unittest.TestCase):
    def test_catalog_has_services(self):
        specs = catalog.load_specs()
        names = {s.name for s in specs}
        self.assertGreater(len(specs), 50)
        self.assertIn("Deepseek", names)
        self.assertIn("Qwen", names)

    def test_enrichment_applied(self):
        specs = {s.name: s for s in catalog.load_specs()}
        deepseek = specs["Deepseek"]
        self.assertEqual(deepseek.transport, "dom_scrape")
        self.assertEqual(deepseek.adapter, "deepseek.json")
        self.assertIn("pilot", deepseek.tags)

    def test_demo_providers_present(self):
        specs = catalog.load_specs()
        demos = [s for s in specs if s.source == "demo"]
        self.assertGreaterEqual(len(demos), 3)
        self.assertTrue(all(s.transport == "mock" for s in demos))


class RegistryTests(unittest.TestCase):
    def test_statuses_without_worker(self):
        reg = Registry()
        by_name = {s.name: s for s in reg.specs}
        # disabled dom_scrape pilot remains disabled without worker
        self.assertEqual(by_name["Deepseek"].status, "disabled")
        self.assertEqual(by_name["Qwen"].status, "needs_browser")
        # mocks are always ready
        self.assertEqual(by_name["Mock Alpha"].status, "ready")
        self.assertIn("Mock Alpha", reg.active_names())
        self.assertNotIn("Deepseek", reg.active_names())

    def test_payload_shape(self):
        reg = Registry()
        payload = reg.providers_payload()
        self.assertIn("active", payload)
        self.assertIn("providers", payload)
        self.assertEqual(payload["count_catalog"], len(payload["providers"]))


if __name__ == "__main__":
    unittest.main()
