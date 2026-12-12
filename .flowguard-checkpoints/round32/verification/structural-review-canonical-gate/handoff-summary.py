"""Write the recorded acceptance and Chinese handoff for a signed U16c tree."""
import json
from pathlib import Path
import re
import subprocess
import sys

work = Path(sys.argv[1]).resolve(strict=True)
records = work / 'u16c-validation'
product = work / 'FlowGuard'
command, argument = sys.argv[2:4]


def git(*args):
    return subprocess.check_output(['git', '-C', str(product), *args], text=True).strip()


def receipt(folder, name):
    values = dict(line.split('=', 1) for line in (folder / (name + '.receipt')).read_text().splitlines())
    assert values['child_exit'] == '0' and values['fully_drained'] == 'True'
    return int(values['reaped_descendants'])


def test_counts(path):
    candidates = [line for line in path.read_text(errors='replace').splitlines()
                  if re.search(r'\b[1-9]\d* passed\b', line)]
    return {key: int(count) for count, key in re.findall(
        r'(\d+) (subtests passed|skipped|deselected|warnings?|unverified|passed)\b', candidates[-1])}


def counts_of(parent, accepted, directory):
    rows = [line.split('\t')[:2] for line in git('diff', '--numstat', parent, accepted, '--', directory).splitlines()]
    added, removed = (sum(int(row[index]) for row in rows) for index in range(2))
    return {'added': added, 'removed': removed, 'net': added - removed}


if command == 'collect':
    evidence = json.loads((records / 'final-scoped.json').read_text())
    assert evidence['independent'] == 'accept'
    assert all((records / f'{name}.exit').read_text().strip() == '0' for name in ('ordinary', 'integration'))
    accepted = (records / 'exact-signoff.commit').read_text().strip()
    assert git('rev-parse', 'HEAD') == accepted and git('rev-parse', 'HEAD^') == evidence['parent']
    assert git('rev-parse', 'HEAD^{tree}') == evidence['tree'] and not git('status', '--porcelain')
    assert git('ls-remote', '--heads', 'origin', 'refs/heads/round32-codex').split('\t', 1)[0] == accepted
    ordinary = (records / 'ordinary.log').read_text()
    assert ordinary.splitlines()[0] == f'{evidence["parent"]} {evidence["tree"]}'
    result = {
        'commit': accepted,
        'parent': evidence['parent'],
        'tree': evidence['tree'],
        'patch_sha256': evidence['sha256'],
        'author_focused_passed': evidence['author_passed'],
        'independent': evidence['independent'],
        'focused': test_counts(records / 'focused.log'),
        'native': test_counts(records / 'ordinary.check-output'),
        'reaped_descendants': receipt(records, 'ordinary'),
        'primary_result': re.findall(r'^FlowGuard 7\.0 .*: (0 red[^;\n]*)(?:;|$)', ordinary, re.M)[-1],
        'source_lines': counts_of(evidence['parent'], accepted, 'flowguard'),
        'test_lines': counts_of(evidence['parent'], accepted, 'tests'),
    }
    assert receipt(records, 'ledger') >= 0 and receipt(records, 'focused') >= 0
    (records / 'acceptance.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
elif command == 'report':
    report = Path(argument).resolve(strict=True)
    backup = (records / 'accepted-evidence.commit').read_text().strip()
    assert re.fullmatch(r'[0-9a-f]{40}', backup)
    result = json.loads((records / 'acceptance.json').read_text())
    lines = report.read_text().splitlines(keepends=True)
    index, = [i for i, line in enumerate(lines) if line.startswith('第 A、B 批已逐项验收和推送')]
    assert '下一项 U16c' in lines[index] and not any(line.startswith('## U16c 已验收') for line in lines)
    lines[index] = (
        '第 A、B 批已逐项验收和推送。第 B 批最后一项以干净提交 69b8dec4 完成完整深度自检。'
        '第 C 批已经验收到 U16c，累计 35 项，约占 68 项核心验收组的 51%。'
        f'FlowGuard 工作分支已核对至 {result["commit"]}。下一项 U16d 扩展可复核的历史发现范围。'
        '源码和恢复证据保存在 FlowGuard，Temp 记录交接与验收。'
        ' [FlowGuard 工作分支](https://github.com/liuyingxuvka/FlowGuard/tree/round32-codex)\n')
    scope = result['source_lines']
    tests = result['test_lines']
    native = result['native']
    other = '，'.join(f'{count} {key}' for key, count in native.items() if key != 'passed')
    section = f'''

## U16c 已验收

旧复核凭证按原算法读取和判定。用上一项已验收代码现场生成的旧写入复核仍然有效，修改同文件的其他声明仍按旧行为过期。新凭证依据成员、复制函数的语法结构、已读完整的标签表、可核实的写入及字段映射。合成对照验证了无关编辑和声明移位保持有效，真实成员、标签、选中对象或字段映射变化后重新提示。补了两次写入在同一行、自动插入分号、标签覆盖和枚举引号内空白的反例。

显式新增复核前用新鲜源码清单、读取器、映射版本及导入范围回查。新增未记录的成员时拒绝沿用旧图，现有目录内容保持不变。新复核只记录现有读取得到的直接证据。无法证明的动态选择、客户端来源、对象改写和未绑定的枚举会获得说明。这次的证据覆盖已映射的直接成员赋值和对象调用。属性删除、间接引用及其他运行时效果由项目测试核验。

| 验收 | 实测结果 |
| --- | --- |
| 作者定向 pytest | {result['author_focused_passed']} 项通过 |
| 独立复核 | 接受确切候选和保留边界 |
| 主工作区补充 pytest | {result['focused']['passed']} 项通过 |
| `python -m flowguard ledger check` | 0 red，0 unverified |
| `python -m flowguard check` | 退出 0，{native['passed']} 项通过，{other}，FlowGuard {result['primary_result']}，回收 {result['reaped_descendants']} 个子进程 |

生产代码新增 {scope['added']} 行、删除 {scope['removed']} 行，净变化 {scope['net']:+d} 行。测试净变化 {tests['net']:+d} 行。确切树 `{result['tree']}`，已推送提交 `{result['commit']}`。 [验收证据](https://github.com/liuyingxuvka/FlowGuard/tree/{backup}/.flowguard-checkpoints/round32/verification/accepted-structural-review-proof)
'''
    report.write_text(''.join(lines) + section)
else:
    raise SystemExit('Expected collect or report')
