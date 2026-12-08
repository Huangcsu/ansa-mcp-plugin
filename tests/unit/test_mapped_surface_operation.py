import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ansa_mcp_bridge.operations import mapped_surface, structured_meshing


class MappedSurfaceOperationTests(unittest.TestCase):
    def test_operation_resolves_deck_and_uses_guarded_ledger_path(self):
        state = Mock(spec=["assert_main"])
        base = Mock()
        expected = {"ok": True, "scope_verified": True}
        params = {
            "deck": None,
            "faces": [{"id": 11}],
            "element_type": "quad",
            "method": "mapped_existing_seeds",
            "seed_scope": {"face_ids": [11], "cons_ids": [31, 32, 33, 34]},
        }
        request = {key: value for key, value in params.items() if key != "deck"}
        resolved_from = {}

        def resolve_deck(_base, value):
            resolved_from.update(value)
            return 1

        with (
            patch.dict(sys.modules, {"ansa": SimpleNamespace(base=base)}),
            patch.object(
                mapped_surface.catalog,
                "_deck",
                side_effect=resolve_deck,
            ) as deck,
            patch.object(
                structured_meshing,
                "_with_operation_ledger",
                return_value=expected,
            ) as run,
        ):
            result = mapped_surface.mapped_surface(state, params)

        self.assertIs(result, expected)
        state.assert_main.assert_called_once_with()
        self.assertEqual(deck.call_count, 1)
        self.assertIs(deck.call_args.args[0], base)
        self.assertEqual(resolved_from, request)
        run.assert_called_once_with(
            state,
            1,
            "mesh_surface",
            {**request, "deck": 1},
        )
        self.assertIsNone(params["deck"])


if __name__ == "__main__":
    unittest.main()
