import importlib.util
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parents[1]
def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

F = load('fetch_contributions')
R = load('render_readme_cards')
NS = {'s': 'http://www.w3.org/2000/svg'}
START = date(2024, 2, 28)
END = date(2024, 3, 1)

def calendar(counts=(2, 0, 5)):
    days = [{'date': (START + timedelta(days=i)).isoformat(), 'weekday': ((START.weekday()+1+i)%7), 'contributionCount': n} for i,n in enumerate(counts)]
    return {'totalContributions': sum(counts), 'weeks': [{'contributionDays': days}], 'months': []}

def repo(i):
    return {'id': i, 'name': f'project-{i}', 'owner': {'login': F.USER}, 'private': False}

def commit(sha, who=F.USER, stamp='2024-02-29T10:00:00Z'):
    return {'sha': sha, 'author': {'login': who}, 'commit': {'author': {'date': stamp}}}

class ActivityV2(unittest.TestCase):
    def test_official_total_and_leap_day(self):
        d = F.normalize_official(calendar(), START, END)
        self.assertEqual(d['total'], 7)
        self.assertEqual([x['date'] for x in d['days']], ['2024-02-28','2024-02-29','2024-03-01'])
        self.assertEqual([x['count'] for x in d['days']], [2,0,5])

    def test_invalid_official_total_rejected(self):
        c = calendar(); c['totalContributions'] = 99
        with self.assertRaises(ValueError): F.normalize_official(c, START, END)

    def test_duplicate_missing_future_negative_rejected(self):
        for case in ('duplicate','missing','future','negative'):
            with self.subTest(case=case):
                c=calendar(); a=c['weeks'][0]['contributionDays']
                if case=='duplicate': a.append(a[0])
                elif case=='missing': a.pop()
                elif case=='future': a[-1]['date']='2024-03-02'
                else: a[0]['contributionCount']=-1
                with self.assertRaises(ValueError): F.normalize_official(c, START, END)

    def test_discovery_and_pagination(self):
        def request(url, token=None, body=None):
            p=urlparse(url); page=int(parse_qs(p.query)['page'][0]);
            if p.path.endswith('/repos'):
                return [repo(i) for i in range(1,101)] if page==1 else [repo(100), repo(101), dict(repo(102),private=True)]
            if p.path.endswith('/project-101/commits'):
                return [commit('a'),commit('b','someone-else')]
            if p.path.endswith('/project-1/commits'):
                return [commit('a') for _ in range(100)] if page==1 else [commit('c')]
            return []
        d=F.fetch_public_fallback(START,END,request=request)
        self.assertEqual(d['total'],2)
        self.assertEqual(d['repository_count'],101)
        self.assertEqual(d['source'],'public_repo_commits_estimate')

    def test_fallback_error_preserves_previous_snapshot(self):
        old=F.normalize_official(calendar(),START,END)
        def fail(*a,**kw): raise OSError('synthetic outage')
        self.assertEqual(F.select_activity(START,END,old,official=fail,fallback=fail)['days'], old['days'])
        self.assertEqual(F.select_activity(START,END,old,official=fail,fallback=fail)['source'],'github_contributions')
        self.assertIsNone(F.select_activity(START,END,None,official=fail,fallback=fail))

    def test_months_reconcile_and_chronological(self):
        days=F.build_commit_calendar(['2023-12-20','2024-02-29','2024-12-01'],date(2023,12,5),date(2024,12,5))
        m=R.monthly_totals(days)
        self.assertEqual(len(m),13)
        self.assertEqual([key for key,n in m], sorted(key for key,n in m))
        self.assertEqual(sum(n for key,n in m),3)

    def test_bars_do_not_overlap_stats(self):
        days=F.build_commit_calendar(['2024-12-01']*20,date(2023,12,5),date(2024,12,5))
        root=ET.fromstring(R.monthly({'days':days,'total':20,'source':'github_contributions'}))
        bars=[x for x in root.findall('s:rect',NS) if x.get('class')=='rise']
        self.assertEqual(len(bars),13)
        self.assertTrue(all(float(x.get('x'))+float(x.get('width'))<500 for x in bars))

    def test_heatmap_exact_dates_and_position(self):
        days=F.build_commit_calendar(['2024-02-29'],START,END)
        root=ET.fromstring(R.graph({'days':days,'total':1,'source':'github_contributions'}))
        cells=[x for x in root.findall('s:rect',NS) if x.get('data-date')]
        self.assertEqual([x.get('data-date') for x in cells],['2024-02-28','2024-02-29','2024-03-01'])
        self.assertEqual([float(x.get('y')) for x in cells],[115,130,145])
        self.assertIn('prefers-reduced-motion', ET.tostring(root,encoding='unicode'))


class ActivityAdditional(unittest.TestCase):
    def test_graphql_payload_and_levels(self):
        c=calendar(); c['weeks'][0]['contributionDays'][0]['contributionLevel']='FIRST_QUARTILE'
        c['weeks'][0]['contributionDays'][1]['contributionLevel']='NONE'
        c['weeks'][0]['contributionDays'][2]['contributionLevel']='FOURTH_QUARTILE'
        def request(url,token=None,body=None):
            self.assertEqual(url,'https://api.github.com/graphql')
            self.assertEqual(body['variables']['login'],F.USER)
            self.assertIn('contributionCalendar',body['query'])
            self.assertEqual(token,'synthetic-token')
            return {'data':{'user':{'contributionsCollection':{'contributionCalendar':c}}}}
        d=F.fetch_official(START,END,token='synthetic-token',request=request)
        self.assertEqual(d['days'][0]['level'],'FIRST_QUARTILE')
        root=ET.fromstring(R.graph(d))
        cells=[x for x in root.findall('s:rect',NS) if x.get('data-date')]
        self.assertEqual([x.get('fill') for x in cells],['#cbd5ff','#e4e4e1','#315bff'])

    def test_graphql_errors_never_accepted(self):
        with self.assertRaises(ValueError):
            F.fetch_official(START,END,token='synthetic-token',request=lambda *a,**k: {'errors':[{'message':'denied'}], 'data':{}})
        with self.assertRaises(ValueError): F.fetch_official(START,END)

    def test_zero_activity_is_valid_when_discovery_succeeds(self):
        d=F.fetch_public_fallback(START,END,request=lambda url,**k: [repo(1)] if '/users/' in url else [])
        self.assertEqual(d['total'],0)
        self.assertEqual(len(d['days']),3)

    def test_partial_fallback_failure_not_published(self):
        def request(url,**k):
            if '/users/' in url: return [repo(1),repo(2)]
            if '/project-1/' in url: return [commit('a')]
            raise OSError('rate limited')
        with self.assertRaises(OSError): F.fetch_public_fallback(START,END,request=request)

    def test_deterministic_render_and_actual_month_positions(self):
        days=F.build_commit_calendar([],date(2024,1,1),date(2024,12,31))
        d={'days':days,'total':0,'source':'public_repo_commits_estimate'}
        self.assertEqual(R.graph(d),R.graph(dict(d,days=list(reversed(days)))))
        self.assertEqual(R.monthly(d),R.monthly(dict(d,days=list(reversed(days)))))
        root=ET.fromstring(R.graph(d))
        labels=[x for x in root.findall('s:text',NS) if x.get('y')=='61']
        self.assertEqual([x.text for x in labels],['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'])
        cells={x.get('data-date'):x for x in root.findall('s:rect',NS) if x.get('data-date')}
        self.assertEqual(labels[1].get('x'),cells['2024-02-01'].get('x'))
        self.assertEqual(len(cells),366)

if __name__=='__main__': unittest.main()
