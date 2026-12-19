import traceback
import sys
import os
import pytest

# Add current dir to path
sys.path.append(os.getcwd())

pytestmark = [pytest.mark.wsl]

if sys.platform.startswith("win"):
    pytest.skip("Linux-only (webui import needs the dependencies in the app image)", allow_module_level=True)

def test_webui_import():
    """Test if webui can be imported and main function exists."""
    print("Attempting to import webui...")
    try:
        import webui
        assert hasattr(webui, 'main'), "webui module should have a main function"
        print("Import successful.")
    except Exception as e:
        pytest.fail(f"Failed to import webui: {e}")

if __name__ == "__main__":
    test_webui_import()

