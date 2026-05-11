import getpass
from pathlib import Path

key_file = Path.home() / ".nemoclaw" / "openrouter-key"
key = getpass.getpass("OpenRouter API key: ").strip()
key_file.write_text(key)
key_file.chmod(0o600)
print(f"Stored in {key_file}")
