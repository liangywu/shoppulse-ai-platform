from pathlib import Path
from pydantic import BaseModel

SKILLS_DIR = Path(__file__).resolve().parent


class AgentSkill(BaseModel):
    name: str
    version: str
    description: str
    instructions: str


def load_skill(skill_name: str) -> AgentSkill:
    path = SKILLS_DIR / f"{skill_name}.md"
    if not path.exists():
        raise FileNotFoundError(f"Skill file not found: {path}")
    raw = path.read_text(encoding="utf-8")
    meta = {"name": skill_name, "version": "1.0", "description": ""}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            header, body = parts[1], parts[2].strip()
            for line in header.strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
    return AgentSkill(
        name=meta["name"],
        version=meta["version"],
        description=meta["description"],
        instructions=body.strip(),
    )
