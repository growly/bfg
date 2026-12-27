"""Keeps a website of the layouts drawn by render_layouts.py for each commit.

It also shows the simulations that simulation/run_simulations.py ran.

The site is a directory of static files:
  index.html           lists the commits
  latest/index.html    the newest commit on the main branch
  <sha>/index.html     the layouts and simulations at one commit
  data/<sha>.json      what the pages are made from
  img/<hash>.png       the pictures, named by a hash of the layout's geometry so
                       that commits which don't change a layout share a picture.
                       Plots of simulations are named by a hash of the file

  gallery.py add      adds a commit, drops old ones and rebuilds the pages
  gallery.py comment  prints a pull request comment about a commit

Only needs the Python standard library.
"""

import argparse
import html
import json
import pathlib
import re
import shutil
import sys

# Commits kept from the main branch. Other branches keep their newest only.
MAIN_COMMITS_KEPT = 30

# Pictures shown in a pull request comment before it just links to the gallery.
MAX_COMMENT_PICTURES = 8

SHA = re.compile(r'[0-9a-f]{40}')
HASH = re.compile(r'[0-9a-f]{20}')
NAME = re.compile(r'\w+')

STYLE = '''
:root { color-scheme: dark; }
body { margin: 0 auto; max-width: 1500px; padding: 1.5rem; background: #101418;
       color: #dee2e6; font: 16px/1.5 system-ui, sans-serif; }
a { color: #74c0fc; }
h1 { margin: 0 0 .25rem; font-size: 1.5rem; overflow-wrap: anywhere; }
.meta, .note { color: #adb5bd; }
.grid { display: grid; gap: 1rem; margin-top: 1.5rem;
        grid-template-columns: repeat(auto-fill, minmax(min(280px, 100%), 1fr)); }
.card { background: #1a2027; border: 1px solid #343a40; border-radius: 8px;
        padding: 1rem; min-width: 0; }
.card h2 { margin: 0; font-size: 1rem; overflow-wrap: anywhere; }
.card p { margin: .25rem 0; font-size: .875rem; }
.card img { display: block; width: 100%; height: 240px; object-fit: contain;
            margin: .75rem 0; }
.card pre { overflow: auto; max-height: 240px; font-size: .75rem; }
.tag { border-radius: 4px; padding: .1rem .4rem; font-size: .75rem;
       font-weight: 600; background: #1864ab; color: #fff; }
.bad { background: #c92a2a; }
h2 { margin: 2.5rem 0 0; font-size: 1.25rem; }
.sim { margin-top: 1rem; }
.sim h3 { margin: 0; font-size: 1rem; }
.sim img { display: block; max-width: 100%; height: auto; margin: .75rem 0; }
.sim table { margin-top: .5rem; font-size: .875rem; }
.scroll { overflow-x: auto; }
.scroll td, .scroll th { overflow-wrap: normal; }
.num { font-variant-numeric: tabular-nums; }
table { border-collapse: collapse; margin-top: 1.5rem; width: 100%; }
td, th { text-align: left; padding: .4rem .8rem .4rem 0;
         border-bottom: 1px solid #343a40; overflow-wrap: anywhere; }
'''


def page(title, body):
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width">'
            f'<title>{html.escape(title)}</title><style>{STYLE}</style></head>'
            f'<body>{body}</body></html>\n')


def load_commits(site):
    """All commits on the site, newest first."""
    commits = [json.loads(p.read_text()) for p in (site / 'data').glob('*.json')]
    return sorted(commits, key=lambda c: c['date'], reverse=True)


def change(commit, result):
    """How a result differs from the commit's baseline, or None."""
    if not commit['base'] or result['status'] != 'ok':
        return None
    before = commit['base']['hashes'].get(result['name'])
    if not before:
        return 'new'
    return 'changed' if before != result['hash'] else None


def missing(commit):
    """Layouts the baseline has that this commit has no result for at all."""
    if not commit['base']:
        return []
    names = {r['name'] for r in commit['results']}
    return sorted(set(commit['base']['hashes']) - names)


def summarise(commit):
    results = commit['results']
    parts = [f'{sum(r["status"] == "ok" for r in results)} layouts']
    for label, count in (
            ('changed', sum(change(commit, r) == 'changed' for r in results)),
            ('new', sum(change(commit, r) == 'new' for r in results)),
            ('failed', sum(r['status'] != 'ok' for r in results)),
            ('with unrouted nets', sum(bool(r.get('unrouted')) for r in results)),
            ('missing', len(missing(commit)))):
        if count:
            parts.append(f'{count} {label}')
    return ', '.join(parts)


def result_card(commit, result):
    name = html.escape(result['name'])
    tags = ''
    label = change(commit, result)
    if label:
        tags += f' <span class="tag">{label}</span>'
    if result['status'] != 'ok':
        return (f'<div class="card"><h2>{name} <span class="tag bad">failed'
                f'</span></h2><pre>{html.escape(result["error"])}</pre></div>')
    if result['unrouted']:
        tags += (f' <span class="tag bad">{result["unrouted"]} route orders '
                 f'failed</span>')
    image = f'../img/{result["hash"]}'
    out = (f'<div class="card"><h2>{name}{tags}</h2>'
           f'<a href="{image}.png"><img src="{image}.thumb.png" loading="lazy" '
           f'alt="Layout of {name}"></a>'
           f'<p>{result["width_um"]} × {result["height_um"]} µm, generated in '
           f'{result["seconds"]} s</p>')
    if label == 'changed':
        before = commit['base']['hashes'][result['name']]
        out += f'<p><a href="../img/{before}.png">Before this change</a></p>'
    if result['note']:
        out += f'<p class="note">{html.escape(result["note"])}</p>'
    return out + '</div>'


def simulation_tests(commit):
    # Commits from before there were simulations don't have these.
    return [t for s in commit.get('simulations', []) for t in s['tests']]


def summarise_simulations(commit):
    tests = simulation_tests(commit)
    if not tests:
        return 'none'
    failed = sum(t['status'] != 'ok' for t in tests)
    return f'{len(tests) - failed} passed' + (
        f', {failed} failed' if failed else '')


def with_unit(value, unit):
    """Formats a number like 4.375e-10 s as 437.5 ps."""
    if value is None:
        return 'failed'
    if value == 0:
        return f'0 {unit}'
    for scale, prefix in ((1, ''), (1e-3, 'm'), (1e-6, 'µ'), (1e-9, 'n'),
                          (1e-12, 'p'), (1e-15, 'f')):
        if abs(value) >= scale:
            break
    return f'{value / scale:.5g} {prefix}{unit}'


def table(header, rows):
    """The cells must already be HTML."""
    head = ''.join(f'<th>{cell}</th>' for cell in header)
    body = ''.join(
        f'<tr>{"".join(f"<td class=num>{cell}</td>" for cell in row)}</tr>'
        for row in rows)
    return (f'<div class="scroll"><table><tr>{head}</tr>{body}</table></div>')


def results_header(key):
    """Turns max_delay_ps into max delay (ps)."""
    for suffix, unit in (('_ps', 'ps'), ('_uw', 'µW')):
        if key.endswith(suffix):
            return f'{key.removesuffix(suffix).replace("_", " ")} ({unit})'
    return key.replace('_', ' ')


def simulation_section(simulation):
    def anchor(test):
        return f'{simulation["name"]}-{test["name"]}'

    def status(test):
        return ('passed' if test['status'] == 'ok'
                else '<span class="tag bad">failed</span>')

    # Whatever needs attention goes first.
    tests = sorted(simulation['tests'], key=lambda t: t['status'] == 'ok')
    out = f'<h2>Simulations of {simulation["name"]}</h2>'
    if simulation['params']:
        out += (f'<p class="note">Generated with '
                f'{html.escape(simulation["params"])}</p>')

    # A table for each set of tests that have the same results.
    groups = {}
    for test in tests:
        groups.setdefault(tuple(test['results']), []).append(test)
    for keys, group in groups.items():
        rows = []
        for test in group:
            values = (test['results'][key] for key in keys)
            rows.append([
                f'<a href="#{anchor(test)}">{test["name"]}</a>', status(test),
                *(html.escape(f'{v:.1f}' if isinstance(v, float) else str(v))
                  for v in values)])
        out += table(['Test', 'Status', *(html.escape(results_header(k))
                                          for k in keys)], rows)

    for test in tests:
        out += (f'<div class="card sim" id="{anchor(test)}">'
                f'<h3>{test["name"]}: {status(test)}</h3>')
        if test['errors']:
            errors = html.escape('\n'.join(test['errors']))
            out += f'<pre>{errors}</pre>'
        if 'plot' in test:
            image = f'../img/{test["plot"]}.png'
            out += (f'<a href="{image}"><img src="{image}" loading="lazy" '
                    f'alt="Waveforms from {test["name"]}"></a>')
        if test['measurements']:
            rows = [[html.escape(m['name']), html.escape(m['description']),
                     html.escape(with_unit(m['value'], m['unit']))]
                    for m in test['measurements']]
            out += (f'<details><summary>{len(rows)} measurements</summary>'
                    f'{table(["Name", "Measurement", "Value"], rows)}'
                    f'</details>')
        out += '</div>'
    return out


def commit_page(commit):
    def order(result):
        # Whatever needs attention goes first.
        return (result['status'] == 'ok', not result.get('unrouted'),
                change(commit, result) is None, result['name'])

    sha = commit['sha']
    body = (f'<p><a href="../">All commits</a></p>'
            f'<h1>{html.escape(commit["subject"])}</h1>'
            f'<p class="meta">{sha[:10]} on {html.escape(commit["branch"])}, '
            f'{html.escape(commit["date"])}. {summarise(commit)}. '
            f'<a href="{html.escape(commit["run_url"])}">CI run, GDS files '
            f'and netlists</a></p>')
    if commit['base']:
        body += (f'<p class="meta">Compared with '
                 f'{commit["base"]["sha"][:10]}.</p>')
    if missing(commit):
        body += (f'<p>No result for: {html.escape(", ".join(missing(commit)))}. '
                 f'See the CI run.</p>')
    cards = ''.join(result_card(commit, r)
                    for r in sorted(commit['results'], key=order))
    simulations = ''.join(map(simulation_section,
                              commit.get('simulations', [])))
    if simulations:
        body += (f'<p class="meta"><a href="#simulations">Simulations</a>: '
                 f'{summarise_simulations(commit)}.</p>')
    elif 'simulations' in commit:
        body += '<p>No simulation results. See the CI run.</p>'
    return page(f'BFG layouts at {sha[:10]}',
                f'{body}<div class="grid">{cards}</div>'
                f'<div id="simulations">{simulations}</div>')


def index_page(commits):
    rows = ''.join(
        f'<tr><td><a href="{c["sha"]}/">{c["sha"][:10]}</a></td>'
        f'<td>{html.escape(c["branch"])}</td><td>{html.escape(c["subject"])}</td>'
        f'<td>{summarise(c)}</td><td>{summarise_simulations(c)}</td>'
        f'<td>{html.escape(c["date"][:10])}</td></tr>'
        for c in commits)
    return page('BFG layouts', (
        '<h1>BFG layouts</h1><p class="meta">Every generator, drawn at each '
        'push. <a href="latest/">Latest on the main branch</a></p>'
        '<table><tr><th>Commit</th><th>Branch</th><th>Subject</th>'
        f'<th>Layouts</th><th>Simulations</th><th>Date</th></tr>{rows}</table>'))


def prune(commits, main_branch, live_branches):
    """Picks the commits to keep from a newest-first list."""
    kept = []
    counts = {}
    for commit in commits:
        branch = commit['branch']
        limit = MAIN_COMMITS_KEPT if branch == main_branch else 1
        if branch not in live_branches or counts.get(branch, 0) >= limit:
            continue
        counts[branch] = counts.get(branch, 0) + 1
        kept.append(commit)
    return kept


def rebuild(site, commits, main_branch):
    """Writes all pages and deletes whatever the commits don't use."""
    keep = {c['sha'] for c in commits}
    for path in site.iterdir():
        if path.is_dir() and SHA.fullmatch(path.name) and path.name not in keep:
            shutil.rmtree(path)
    for path in (site / 'data').glob('*.json'):
        if path.stem not in keep:
            path.unlink()

    hashes = set()
    for commit in commits:
        hashes.update(r['hash'] for r in commit['results'] if 'hash' in r)
        hashes.update(t['plot'] for t in simulation_tests(commit)
                      if 'plot' in t)
        if commit['base']:
            hashes.update(commit['base']['hashes'].values())
    for path in (site / 'img').glob('*.png'):
        if path.name.split('.')[0] not in hashes:
            path.unlink()

    for commit in commits:
        (site / commit['sha']).mkdir(exist_ok=True)
        (site / commit['sha'] / 'index.html').write_text(commit_page(commit))
    for commit in commits:
        if commit['branch'] == main_branch:
            (site / 'latest').mkdir(exist_ok=True)
            (site / 'latest' / 'index.html').write_text(commit_page(commit))
            break
    (site / 'index.html').write_text(index_page(commits))
    # Stops GitHub Pages from running the files through Jekyll.
    (site / '.nojekyll').touch()


def add_simulations(site, directory):
    """Copies plots to the site. Returns the results."""
    simulations = []
    for path in sorted(directory.rglob('*.json')):
        simulation = json.loads(path.read_text())
        for test in [simulation, *simulation['tests']]:
            if not NAME.fullmatch(test['name']):
                sys.exit(f'bad name in {path}')
        for test in simulation['tests']:
            if 'plot' in test:
                if not HASH.fullmatch(test['plot']):
                    sys.exit(f'bad hash in {path}')
                shutil.copyfile(
                    path.parent / simulation['name'] / test['name'] / 'plot.png',
                    site / 'img' / f'{test["plot"]}.png')
        simulations.append(simulation)
    return simulations


def add(args):
    if not SHA.fullmatch(args.sha):
        sys.exit(f'not a full commit hash: {args.sha}')
    for directory in ('data', 'img'):
        (args.site / directory).mkdir(parents=True, exist_ok=True)

    results = []
    for path in sorted(args.results.rglob('*.json')):
        result = json.loads(path.read_text())
        # These end up in paths and in Markdown.
        if not NAME.fullmatch(result['name']):
            sys.exit(f'bad generator name in {path}')
        if result['status'] == 'ok':
            if not HASH.fullmatch(result['hash']):
                sys.exit(f'bad hash in {path}')
            for suffix in ('png', 'thumb.png'):
                shutil.copyfile(path.with_name(f'{result["name"]}.{suffix}'),
                                args.site / 'img' / f'{result["hash"]}.{suffix}')
        results.append(result)
    if not results:
        sys.exit(f'no results in {args.results}')

    commits = [c for c in load_commits(args.site) if c['sha'] != args.sha]

    # Compare with the nearest ancestor on the main branch that we have.
    published = {c['sha']: c for c in commits if c['branch'] == args.main_branch}
    base = None
    for sha in args.ancestors.read_text().split():
        if sha in published:
            base = {
                'sha': sha,
                'hashes': {r['name']: r['hash']
                           for r in published[sha]['results'] if 'hash' in r},
            }
            break

    subject = (args.subject.splitlines() or [''])[0]
    commit = {
        'sha': args.sha, 'branch': args.branch, 'subject': subject,
        'date': args.date, 'run_url': args.run_url, 'base': base,
        'results': results,
    }
    if args.simulations:
        commit['simulations'] = add_simulations(args.site, args.simulations)
    (args.site / 'data' / f'{args.sha}.json').write_text(
        json.dumps(commit, indent=1) + '\n')

    live = set(args.live_branches.read_text().split()) | {args.main_branch}
    commits = prune(load_commits(args.site), args.main_branch, live)
    rebuild(args.site, commits, args.main_branch)


def comment(args):
    path = args.site / 'data' / f'{args.sha}.json'
    if not SHA.fullmatch(args.sha) or not path.exists():
        return  # Not published (yet).
    commit = json.loads(path.read_text())

    def picture(layout_hash):
        image = f'{args.image_url}/{layout_hash}'
        return f'<a href="{image}.png"><img src="{image}.thumb.png" width="360"></a>'

    print(f'### Layouts\n\n{summarise(commit)} at {args.sha[:10]}. '
          f'[See them all]({args.page_url}/{args.sha}/)\n')
    if 'simulations' in commit:
        print(f'Simulations: {summarise_simulations(commit)}. [See the plots '
              f'and measurements]({args.page_url}/{args.sha}/#simulations)\n')
        for test in simulation_tests(commit):
            if test['status'] != 'ok':
                print(f'- **{test["name"]}** failed')
        print()
    if not commit['base']:
        print('There is nothing on the main branch to compare with yet.')
        return
    print(f'Compared with {commit["base"]["sha"][:10]}:\n')

    failed = [r['name'] for r in commit['results'] if r['status'] != 'ok']
    if failed:
        print(f'- **Failed:** {", ".join(failed)}')
    if missing(commit):
        print(f'- **No result:** {", ".join(missing(commit))}')
    for r in commit['results']:
        if r.get('unrouted'):
            print(f'- **{r["name"]}:** {r["unrouted"]} route orders failed')

    changed = [r for r in commit['results'] if change(commit, r)]
    if not changed:
        print('\nNo layouts changed.')
        return
    print('\n| Layout | Before | After |\n|---|---|---|')
    for r in changed[:MAX_COMMENT_PICTURES]:
        before = commit['base']['hashes'].get(r['name'])
        print(f'| {r["name"]} | {picture(before) if before else "new"} '
              f'| {picture(r["hash"])} |')
    if len(changed) > MAX_COMMENT_PICTURES:
        rest = ', '.join(r['name'] for r in changed[MAX_COMMENT_PICTURES:])
        print(f'\nAlso changed: {rest}')


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)

    p = commands.add_parser('add')
    p.set_defaults(run=add)
    p.add_argument('--site', type=pathlib.Path, required=True)
    p.add_argument('--results', type=pathlib.Path, required=True,
                   help='searched recursively for render_layouts.py output')
    p.add_argument('--simulations', type=pathlib.Path,
                   help='searched recursively for run_simulations.py output')
    p.add_argument('--sha', required=True)
    p.add_argument('--branch', required=True)
    p.add_argument('--subject', required=True)
    p.add_argument('--date', required=True, help='ISO 8601, in UTC')
    p.add_argument('--run_url', required=True)
    p.add_argument('--ancestors', type=pathlib.Path, required=True,
                   help='file of ancestor commit hashes, nearest first')
    p.add_argument('--live_branches', type=pathlib.Path, required=True,
                   help='file of branches that exist; others are dropped')
    p.add_argument('--main_branch', default='master')

    p = commands.add_parser('comment')
    p.set_defaults(run=comment)
    p.add_argument('--site', type=pathlib.Path, required=True)
    p.add_argument('--sha', required=True)
    p.add_argument('--page_url', required=True)
    p.add_argument('--image_url', required=True)

    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    main()
