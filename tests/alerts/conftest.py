import sys
from pathlib import Path

# Katalog główny repo na sys.path, żeby `import backend.alerts` działał bez instalacji pakietu
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
