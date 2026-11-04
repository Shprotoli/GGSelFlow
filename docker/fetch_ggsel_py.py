"""
Скачивает исходники ggsel_py с GitHub (архив ветки, тега или коммита) и распаковывает в папку.

    python fetch_ggsel_py.py <owner/repo> <ref> <dest>

Используется при сборке образа вместо git: нужен только Python из базового образа.
"""
import io
import sys
import tarfile
import urllib.request
from pathlib import Path


def main(repo: str, ref: str, dest: str) -> None:
    url = f"https://codeload.github.com/{repo}/tar.gz/{ref}"
    print(f"Загрузка ggsel_py: {url}")
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()

    target = Path(dest)
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        members = []
        for member in archive.getmembers():
            # Архив GitHub кладёт всё в папку `<repo>-<ref>/`: она отбрасывается
            _, _, relative = member.name.partition("/")
            if not relative:
                continue
            member.name = relative
            members.append(member)
        archive.extractall(target, members=members, filter="data")

    if not (target / "ggsel_py" / "__init__.py").is_file():
        sys.exit(f"В {repo}@{ref} нет пакета ggsel_py")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
