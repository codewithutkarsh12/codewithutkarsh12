import importlib.util
import unittest
import urllib.error
import os
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

F = load('fetch_contributions')
C = load('render_readme_cards')
NS = {'s': 'http://www.w3.org/2000/svg'}
START, END = date(2024, 2, 28), date(2024, 3, 1)

def fixture():
    days = [{'date': str(START + timedelta(days=i)), 'weekday': (START.weekday()+i+1)%7,
             'contributionCount': i} for i in range(3)]
    return {'data': {'user': {'contributionsCollection': {'contributionCalendar': {
        'totalContributions': 3, 'weeks': [{'contributionDays': days}], 'months': []}}}}}

def repo(i):
    return {'id': i, 'name': f'repo-{i}', 'owner': {'login': F.USER}, 'private': False}

def commit(sha, day='2024-02-29T23:30:00-02:00', user=None):
    return {'sha': sha, 'author': {'login': user or F.USER}, 'commit': {'author': {'date': day}}}

class DataTests(unittest.TestCase):
    def test_official_total_and_leap_day(self):
        result = F.normalize_official(fixture(), START, END)
        self.assertEqual(result['total'], 3)
        self.assertEqual([d['date'] for d in result['days']], ['2024-02-28','2024-02-29','2024-03-01'])

    def test_official_rejects_mismatch_missing_duplicate_and_future(self):
        for change in ('total', 'missing', 'duplicate', 'future', 'error', 'negative', 'weekday'):
            with self.subTest(change=change):
                data = fixture(); cal = data['data']['user']['contributionsCollection']['contributionCalendar']; days = cal['weeks'][0]['contributionDays']
                if change == 'total': cal['totalContributions'] = 4
                elif change == 'missing': days.pop(0)
                elif change == 'duplicate': days.append(days[0])
                elif change == 'future': days[-1]['date'] = '2024-03-02'
                elif change == 'error': data['errors'] = [{'message':'denied'}]
                elif change == 'negative': days[0]['contributionCount'] = -1
                elif change == 'weekday': days[0]['weekday'] = 0
                with self.assertRaises(ValueError): F.normalize_official(data, START, END)

    def test_repository_pagination_and_private_exclusion(self):
        second = [repo(99), repo(100), {**repo(101), 'private': True}, {**repo(102), 'owner': {'login':'other'}}]
        with patch.object(F, 'request_json', side_effect=[[repo(i) for i in range(100)], second]):
            self.assertEqual(F.discover_repositories(), [f'repo-{i}' for i in range(101)])

    def test_fallback_deduplicates_sha_filters_author_and_normalizes_utc(self):
        with patch.object(F,'discover_repositories',return_value=['new','other']), patch.object(F,'request_json',side_effect=[[commit('a'),commit('b',user='bot'),commit('c','2024-03-02T00:00:00Z')],[commit('a'),commit('d','2024-02-29T00:00:00Z')]]):
            result=F.fetch_public_calendar(START, END)
        self.assertEqual(result['total'],2)
        self.assertEqual([d['count'] for d in result['days']],[0,1,1])
        self.assertEqual(result['source'],'public_repo_commits')

    def test_api_failure_preserves_official_and_never_uses_fallback(self):
        cached=F.normalize_official(fixture(),START,END)
        with patch.object(F,'fetch_official',side_effect=ValueError('denied')), patch.object(F,'fetch_public_calendar') as fallback:
            result=F.select_activity(START+timedelta(days=1),END+timedelta(days=1),cached)
        fallback.assert_not_called()
        self.assertEqual(result['total'],3)
        self.assertEqual(result['status'],'cached')
        self.assertEqual(result['days'],cached['days'])

    def test_fallback_failure_not_zero_and_empty_success_is_zero(self):
        with patch.object(F,'fetch_official',side_effect=ValueError()), patch.object(F,'fetch_public_calendar',side_effect=ValueError()):
            self.assertIsNone(F.select_activity(START,END,None))
        with patch.object(F,'discover_repositories',return_value=[]):
            self.assertEqual(F.fetch_public_calendar(START,END)['total'],0)

    def test_empty_estimate_does_not_erase_previously_nonzero_cache(self):
        cached = F.make_payload('public_repo_commits', [{'date': str(START+timedelta(days=i)), 'count': i} for i in range(3)], START, END, 'Estimate')
        empty = F.make_payload('public_repo_commits', [{'date': str(START+timedelta(days=i)), 'count': 0} for i in range(3)], START, END, 'Estimate')
        with patch.object(F,'fetch_official',side_effect=ValueError()), patch.object(F,'fetch_public_calendar',return_value=empty):
            result = F.select_activity(START,END,cached)
        self.assertEqual(result['total'],3)
        self.assertEqual(result['status'],'cached')

    def test_rate_limit_preserves_cache(self):
        cached=F.make_payload('public_repo_commits', [{'date': str(START+timedelta(days=i)), 'count': i} for i in range(3)], START, END, 'Estimate')
        limited=urllib.error.HTTPError(F.API,429,'rate limited',None,None)
        with patch.object(F,'fetch_official',side_effect=limited), patch.object(F,'fetch_public_calendar',side_effect=limited):
            self.assertEqual(F.select_activity(START,END,cached)['status'],'cached')

    def test_graphql_query_uses_variables_and_official_dates(self):
        with patch.dict(os.environ, {'ACTIVITY_READ_TOKEN':'synthetic-test-only'}, clear=True), patch.object(F,'request_json',return_value=fixture()) as request:
            self.assertEqual(F.fetch_official(START,END)['total'],3)
        url,body=request.call_args.args
        self.assertEqual(url,F.API+'/graphql')
        self.assertEqual(body['variables'],{'login':F.USER,'from':'2024-02-28T00:00:00Z','to':'2024-03-01T23:59:59Z'})
        self.assertNotIn('synthetic-test-only',str(body))

    def test_non_github_origin_rejected_before_network(self):
        with self.assertRaises(ValueError): F.request_json('https://example.org/graphql')

class LayoutTests(unittest.TestCase):
    def data(self):
        start=date(2023,12,30)
        return {'source':'github_contributions','total':366,'days':[{'date':str(start+timedelta(days=i)),'count':1} for i in range(366)]}

    def test_monthly_bar_right_edges_do_not_cross_divider(self):
        root=ET.fromstring(C.monthly(self.data()))
        bars=[n for n in root.findall('s:rect',NS) if n.get('class')=='rise']
        self.assertTrue(bars)
        self.assertTrue(all(float(n.get('x'))+float(n.get('width'))<500 for n in bars))

    def test_monthly_totals_include_both_partial_decembers(self):
        months=C.monthly_counts(self.data()['days'])
        self.assertEqual(len(months),13)
        self.assertEqual(months[0][0],'2023-12')
        self.assertEqual(months[-1][0],'2024-12')
        self.assertEqual(sum(v for _,v in months),366)

    def test_calendar_renders_only_actual_dates_sunday_aligned(self):
        root=ET.fromstring(C.graph(self.data()))
        cells=root.findall('.//s:rect[@data-date]',NS)
        self.assertEqual(len(cells),366)
        self.assertEqual(cells[0].get('data-date'),'2023-12-30')
        self.assertEqual(cells[-1].get('data-date'),'2024-12-29')
        self.assertEqual(float(cells[0].get('y')),160)
        self.assertEqual(float(cells[1].get('y')),70)
        labels=root.findall('.//s:text[@data-month]',NS)
        self.assertEqual([n.get('data-month') for n in labels],sorted(n.get('data-month') for n in labels))
        self.assertEqual(labels[0].get('data-month'),'2023-12')

    def test_animation_and_reduced_motion_preserved(self):
        svg=C.graph(self.data())+C.monthly(self.data())
        for marker in ['@keyframes enter','@keyframes rise','prefers-reduced-motion']:
            self.assertIn(marker,svg)

if __name__=='__main__': unittest.main()
