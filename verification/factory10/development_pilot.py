"""Exercise ten local Factory jobs without production accounts or services."""
import argparse
import multiprocessing
import os
from pathlib import Path

from verification.factory10.accept_release import HERE, Runner, inspect_corpus, load, sha256


PRODUCTION_BLOCKERS = (
    'Production remote-source retrieval and live private Drive delivery',
    'Automatic semantic review on the target GPU',
    'Deployed worker and application restart',
)


def story_covers_window(candidates, window, parts, overlap):
    if len(candidates) != parts or not candidates:
        return False
    bounds = [(candidate['start_seconds'], candidate['end_seconds']) for candidate in candidates]
    return (abs(bounds[0][0]) < .001 and
            abs(bounds[-1][1] - (window['end'] - window['start'])) < .001 and
            all(start < end for start, end in bounds) and
            all(start < next_start < end < next_end and abs(end - next_start - overlap) < .001
                for (start, end), (next_start, next_end) in zip(bounds, bounds[1:])) and
            [candidate.get('part') for candidate in candidates] == list(range(1, parts + 1)))


class LocalPilot(Runner):
    def request(self, job):
        request = super().request(job)
        if job['kind'] == 'story':
            request = self.request_type.model_validate({
                **request.model_dump(), 'workflow': 'story', 'story_count': job['parts'],
                'series_overlap': job['overlap'], 'audio_mode': 'silent',
            })
        return request

    def process(self, job_id):
        state = self.store.get(job_id)
        result = state['result']
        if self.cancellation is None and self.cancel_revision and result.get('preview_pending'):
            claim = self.store.claim('factory10-development-cancel')
            if not claim or claim['job']['id'] != job_id:
                raise RuntimeError('Expected preview was not claimable for cancellation')
            previous = result['previous_timeline_outputs']
            self.store.cancel(job_id)
            self.pipeline.process(claim)
            cancelled = self.store.get(job_id)['state'] == 'CANCELLED'
            preserved = bool(previous) and self.validate_files(job_id, previous)
            retried = self.store.retry(job_id)
            self.cancellation = {'cancelled': cancelled, 'preserved': preserved, 'retry_queued': retried,
                                 'prior_hashes': [item['output_hash'] for item in previous]}
            if not all((cancelled, preserved, retried)):
                raise RuntimeError('Cancelled preview did not preserve the previous output and resume cleanly')
        return super().process(job_id)

    def evidence(self, state):
        return {**super().evidence(state), 'job_id': state['id'],
                'events': list(reversed(self.store.events(state['id'])))}

    def validate_files(self, job_id, outputs):
        root = self.config.SCRATCH / job_id
        return all(item.get('validation', {}).get('validated') is True and
                   item['validation'].get('frames_decoded', 0) > 0 and
                   (root / item['name']).is_file() and sha256(root / item['name']) == item['output_hash']
                   for item in outputs)

    def run_case(self, job):
        self.cancel_revision = job.get('cancel_revision', False)
        self.cancellation = None
        result = self.run(job)
        result['cancellation'] = self.cancellation
        if result['status'] == 'PASS':
            if not self.validate_files(result['job_id'], result['outputs']):
                result.update(status='FAIL', detail='Retained output did not match its decoded media report')
            elif job['kind'] == 'story' and not (
                len(result['outputs']) == job['parts'] and story_covers_window(
                    result['candidates'], job['windows'][0], job['parts'], job['overlap'])
            ):
                result.update(status='FAIL', detail='Story did not cover its window with the requested overlap')
            elif job['kind'] == 'longs' and len({
                entry['source_id'] for entry in (result.get('timeline') or {}).get('segments', [])
            }) < 2:
                result.update(status='FAIL', detail='Longs timeline did not use two sources')
            elif job['kind'] == 'longs' and abs(
                result['outputs'][0]['duration'] - job['settings']['target_duration']
            ) > .05 * job['settings']['target_duration']:
                result.update(status='FAIL', detail='Longs export missed its target duration by more than 5%')
            elif self.cancel_revision:
                original = result['revision']['original']['outputs']
                if not self.cancellation or not self.validate_files(result['job_id'], original):
                    result.update(status='FAIL', detail='Cancellation and retry did not preserve the previous export')
        return result


def run_batch(out, corpus_root, config_path, plan_path, batch):
    os.environ.update(PYTHON_DOTENV_DISABLED='1', FACTORY_DATA=str(out / 'workspace'),
                      FACTORY_SCRATCH=str(out / 'workspace' / 'scratch'), FACTORY_HOST_LOCK_DIR=str(out / 'locks'),
                      OLLAMA_URL='http://127.0.0.1:1', FFMPEG_ENCODER='x264')
    from jsonfile import write_json_atomic

    corpus = load(plan_path)
    # Validate the same authorized input and window contracts as acceptance.
    supported = {**corpus, 'jobs': [{**job, 'kind': 'shorts'} if job['kind'] == 'story' else job
                                    for job in corpus['jobs']]}
    sources, _ = inspect_corpus(supported, corpus_root, 'development')
    profile = load(config_path)
    profile['job_defaults'].update(visual_model=None, max_visual_model_calls=0, max_text_model_calls=0)
    profile['shorts'].update(visual_model=None, max_visual_model_calls=0)
    runner = LocalPilot(profile, sources, False, out)
    runner.prepare(out / 'workspace')
    report = {'pid': os.getpid(), 'reopened': [], 'jobs': []}
    if batch == 2:
        prior = load(out / 'batch-1.json')['jobs']
        for job in prior:
            job_id = job.get('job_id')
            state = runner.store.get(job_id) if job_id else None
            passed = (state is not None and state['state'] == 'READY' and bool(job['outputs'])
                      and runner.validate_files(job_id, job['outputs']))
            report['reopened'].append({'job': job['job'], 'preserved': passed})
    report_path = out / f'batch-{batch}.json'
    write_json_atomic(report_path, report, indent=2)
    for job in corpus['jobs'][(batch - 1) * 5:batch * 5]:
        result = runner.run_case(job)
        report['jobs'].append(result)
        write_json_atomic(report_path, report, indent=2)
        print(f"{result['job']}: {result['status']} ({result.get('state', result['detail'])})", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    corpus_root = args.corpus_root.resolve()
    plan_path = HERE / 'DEVELOPMENT_PILOT.json'
    config_path = HERE / 'STABLE_PROFILE.json'

    from factory.reproducibility import application_commit
    from jsonfile import write_json_atomic

    corpus = load(plan_path)
    if len(corpus['jobs']) != 10 or any('file' not in source for source in corpus['sources']):
        raise ValueError('The development pilot requires ten declared jobs and local recordings')
    report = {'schema_version': 1, 'mode': 'development', 'production_status': 'BLOCKED',
              'production_blockers': PRODUCTION_BLOCKERS, 'commit': application_commit(),
              'plan_sha256': sha256(plan_path), 'config_sha256': sha256(config_path), 'batches': []}
    sources, _ = inspect_corpus({**corpus, 'jobs': []}, corpus_root, 'development')
    report['source_sha256'] = {source_id: sha256(source['path']) for source_id, source in sources.items()}
    try:
        for batch in (1, 2):
            process = multiprocessing.get_context('spawn').Process(
                target=run_batch, args=(out, corpus_root, config_path, plan_path, batch),
            )
            process.start()
            process.join()
            path = out / f'batch-{batch}.json'
            entry = load(path) if path.is_file() else {}
            report['batches'].append({**entry, 'exit_code': process.exitcode})
            if process.exitcode != 0:
                break
    finally:
        jobs = [job for batch in report['batches'] for job in batch.get('jobs', [])]
        reopened = report['batches'][-1].get('reopened', []) if report['batches'] else []
        report['passed_jobs'] = sum(job['status'] == 'PASS' for job in jobs)
        report['previous_outputs_reopened'] = sum(item['preserved'] for item in reopened)
        report['development_status'] = ('PASS' if report['passed_jobs'] == 10 and
                                        report['previous_outputs_reopened'] == 5 and
                                        all(batch['exit_code'] == 0 for batch in report['batches']) else 'FAIL')
        write_json_atomic(out / 'results.json', report, indent=2)
    print(out / 'results.json')
    return int(report['development_status'] != 'PASS')


if __name__ == '__main__':
    raise SystemExit(main())
