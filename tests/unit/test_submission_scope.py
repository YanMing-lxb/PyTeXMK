"""`.fls` 硬前置与依赖收集范围：缺失/空白/不覆盖主文件即阻断，不再后缀兜底。"""

from pathlib import Path

import pytest

from pytexmk.core.submission import MissingFlsError
from pytexmk.core.submission.collect import _fls_files, _require_fls


def _write_fls(root: Path, auxdir: Path, main_name: str, rel_inputs: list[str]) -> None:
    auxdir.mkdir(parents=True, exist_ok=True)
    lines = [f'PWD {root}']
    for rel in rel_inputs:
        lines.append(f'INPUT {root / rel}')
    (auxdir / f'{main_name}.fls').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def test_require_fls_missing_raises(tmp_path: Path) -> None:
    auxdir = tmp_path / 'Auxiliary'
    main = tmp_path / 'main.tex'
    main.write_text(r'\documentclass{article}\begin{document}x\end{document}', encoding='utf-8')
    with pytest.raises(MissingFlsError) as exc:
        _require_fls(tmp_path, auxdir, 'main', main)
    assert exc.value.fls_path == auxdir / 'main.fls'
    assert exc.value.main_file == main


def test_require_fls_empty_raises(tmp_path: Path) -> None:
    auxdir = tmp_path / 'Auxiliary'
    auxdir.mkdir()
    (auxdir / 'main.fls').write_text('', encoding='utf-8')
    main = tmp_path / 'main.tex'
    main.write_text(r'\documentclass{article}', encoding='utf-8')
    with pytest.raises(MissingFlsError):
        _require_fls(tmp_path, auxdir, 'main', main)


def test_require_fls_does_not_cover_main_raises(tmp_path: Path) -> None:
    _write_fls(tmp_path, tmp_path / 'Auxiliary', 'main', ['other.tex'])
    (tmp_path / 'other.tex').write_text('% other', encoding='utf-8')
    main = tmp_path / 'main.tex'
    main.write_text(r'\documentclass{article}', encoding='utf-8')
    with pytest.raises(MissingFlsError):
        _require_fls(tmp_path, tmp_path / 'Auxiliary', 'main', main)


def test_require_fls_accepted(tmp_path: Path) -> None:
    main = tmp_path / 'main.tex'
    main.write_text(r'\documentclass{article}', encoding='utf-8')
    _write_fls(tmp_path, tmp_path / 'Auxiliary', 'main', ['main.tex'])
    fls = _require_fls(tmp_path, tmp_path / 'Auxiliary', 'main', main)
    assert fls.name == 'main.fls'


def test_fls_files_excludes_auxiliary_and_images(tmp_path: Path) -> None:
    (tmp_path / 'Auxiliary').mkdir()
    (tmp_path / 'Auxiliary' / 'aux.bib').write_text('@misc{x,{}}', encoding='utf-8')
    (tmp_path / 'main.tex').write_text(r'\documentclass{article}', encoding='utf-8')
    (tmp_path / 'main.bib').write_text('@misc{x,{}}', encoding='utf-8')
    fls = tmp_path / 'Auxiliary' / 'main.fls'
    fls.write_text(
        '\n'.join([
            f'PWD {tmp_path}',
            f'INPUT {tmp_path / "main.tex"}',
            f'INPUT {tmp_path / "main.bib"}',
            f'INPUT {tmp_path / "Auxiliary" / "aux.bib"}',
        ]) + '\n',
        encoding='utf-8',
    )
    files = _fls_files(tmp_path, fls)
    rels = {p.relative_to(tmp_path).as_posix() for p in files}
    assert 'main.tex' in rels
    assert 'main.bib' in rels
    assert 'Auxiliary/aux.bib' not in rels
