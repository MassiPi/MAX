import sys
from pathlib import Path

# Import the library as a stand-alone package (no Home Assistant needed).
sys.path.insert(0, str(Path(__file__).parents[1] / "custom_components" / "max"))
sys.path.insert(0, str(Path(__file__).parent))
