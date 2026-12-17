from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_required_project_documents_exist() -> None:
    required = [
        ROOT / "README.md",
        ROOT / "docs" / "PRD.md",
        ROOT / "docs" / "DATA_CONTRACT.md",
        ROOT / "docs" / "ACCEPTANCE.md",
        ROOT / ".env.example",
    ]

    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    assert not missing, f"missing project files: {missing}"


def test_sample_data_is_anonymized() -> None:
    sample_dir = ROOT / "data" / "samples"
    samples = list(sample_dir.glob("*.md"))

    assert len(samples) >= 3
    content = "\n".join(path.read_text(encoding="utf-8") for path in samples)
    assert "匿名样例" in content
    assert "MODEL_API_KEY=" not in content
