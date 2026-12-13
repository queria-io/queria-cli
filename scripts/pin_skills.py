"""Print SKILLS_SHA256 for a queria-io/skills tag, to pin it in src/queria/skills.py.

    uv run python scripts/pin_skills.py v0.8.1
"""

import sys

from queria import skills

url = f"https://github.com/queria-io/skills/archive/refs/tags/{sys.argv[1]}.tar.gz"
print(skills.digest(skills.read_archive(skills._get(url))))
