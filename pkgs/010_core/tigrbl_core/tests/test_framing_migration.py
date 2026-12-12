"""Check import behavior in a fresh interpreter, independent of collection order."""

import subprocess
import sys
import textwrap


def test_framing_import_migration():
    subprocess.run(
        [
            sys.executable,
            "-c",
            textwrap.dedent(
                """
                import sys
                import warnings
                warnings.filterwarnings("error", message=r"tigrbl_core[.]_spec[.]framing")
                from tigrbl_core._spec import binding_spec, framing
                assert "tigrbl_core._spec.framing.compatibility" not in sys.modules
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always", DeprecationWarning)
                    import tigrbl_core._spec.framing.compatibility as legacy
                assert len(caught) == 1
                warning = caught[0]
                assert warning.category is DeprecationWarning
                assert warning.filename == "<string>"
                assert "from tigrbl_core._spec.framing instead" in str(warning.message)
                assert "from tigrbl import MultipartFramingSpec" in str(warning.message)
                for name in vars(legacy):
                    if not name.startswith("_"):
                        assert getattr(legacy, name) is getattr(framing, name), name
                assert binding_spec.JsonRpcFramingSpec is framing.JsonRpcFramingSpec
                """
            ),
        ],
        check=True,
    )
