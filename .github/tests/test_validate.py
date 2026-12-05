"""Rejection fixtures for the public defaults contract; no real credentials."""

import copy
import importlib.util
import os
from pathlib import Path
import random
import shlex
import string
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("validate", ROOT / ".github/scripts/validate.py")
validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validator)


class IconFormTests(unittest.TestCase):
    def setUp(self):
        self.form = validator.load_yaml(ROOT / ".github/ISSUE_TEMPLATE/icon-request.yml")

    def field(self, form, field_id):
        return next(x for x in form["body"] if x.get("id") == field_id)

    def reject(self, form, message=".+"):
        with self.assertRaisesRegex(validator.Invalid, message):
            validator.validate_icon_form(form)

    def test_existing_form(self):
        validator.validate_icon_form(self.form)

    def test_task_and_icon_contracts_are_not_interchangeable(self):
        with self.assertRaises(validator.Invalid):
            validator.validate_form(self.form)
        with self.assertRaises(validator.Invalid):
            validator.validate_icon_form(validator.load_yaml(ROOT / ".github/ISSUE_TEMPLATE/task.yml"))

    def test_missing_or_optional_required_field(self):
        for field in validator.ICON_FIELDS:
            with self.subTest(field=field):
                form = copy.deepcopy(self.form)
                form["body"] = [x for x in form["body"] if x.get("id") != field]
                self.reject(form, "required fields")
                form = copy.deepcopy(self.form)
                self.field(form, field)["validations"]["required"] = False
                self.reject(form, "must be required")

    def test_source_options_are_exact(self):
        for options in (["lucide", "simple-icons", "vendored"], ["lucide", "simple-icons", "custom", "vendored"],
                        ["lucide", "simple-icons", "vendored", "custom", "other"]):
            with self.subTest(options=options):
                form = copy.deepcopy(self.form)
                self.field(form, "source")["attributes"]["options"] = options
                self.reject(form, "dropdown choices")
        form = copy.deepcopy(self.form)
        self.field(form, "source")["attributes"]["multiple"] = True
        self.reject(form, "single choice")

    def test_metadata_and_types(self):
        for key, value in (("name", "Task"), ("labels", ["agent"]), ("projects", []), ("unknown", "typo")):
            with self.subTest(key=key):
                form = copy.deepcopy(self.form)
                form[key] = value
                self.reject(form)
        form = copy.deepcopy(self.form)
        self.field(form, "name")["type"] = "input"
        self.reject(form, "unsupported field type")


class DefaultsTests(unittest.TestCase):
    def setUp(self):
        self.form = validator.load_yaml(ROOT / ".github/ISSUE_TEMPLATE/task.yml")

    def reject(self, form, message):
        with self.assertRaisesRegex(validator.Invalid, message):
            validator.validate_form(form)

    def test_existing_form(self):
        validator.validate_form(self.form)

    def test_missing_and_optional_required_fields(self):
        for field in ("goal", "scope", "done", "verify", "product", "size", "risk"):
            with self.subTest(field=field):
                form = copy.deepcopy(self.form)
                form["body"] = [x for x in form["body"] if x.get("id") != field]
                self.reject(form, "required fields")
                form = copy.deepcopy(self.form)
                next(x for x in form["body"] if x.get("id") == field)["validations"]["required"] = False
                self.reject(form, "must be required")

    def test_duplicate_id(self):
        self.form["body"].append(copy.deepcopy(self.form["body"][1]))
        self.reject(self.form, "duplicate field ID")

    def test_schema_rejections(self):
        for mutate in (
            lambda f: f.update(description=False),
            lambda f: f.update(body={}),
            lambda f: f.update(unknown="typo"),
            lambda f: f["body"][1].update(type="textrea"),
            lambda f: f["body"][1]["validations"].update(required="true"),
            lambda f: f["body"][1]["attributes"].update(render=False),
            lambda f: f["body"][1].update(id="bad id"),
            lambda f: f["body"][1].update(id=123),
        ):
            form = copy.deepcopy(self.form)
            mutate(form)
            with self.subTest(form=form):
                self.reject(form, ".+")

    def test_dropdowns_and_defaults(self):
        for field in ("product", "size", "risk"):
            for options in (["wrong"], [True], ["low", "low"]):
                form = copy.deepcopy(self.form)
                next(x for x in form["body"] if x.get("id") == field)["attributes"]["options"] = options
                self.reject(form, ".+")
        for key, value in (("labels", []), ("projects", ["verbanium-lab/1"])):
            form = copy.deepcopy(self.form)
            form[key] = value
            self.reject(form, "default")

    def test_yaml_errors_and_duplicate_keys(self):
        for contents in ("body: [", "name: Task\nname: Other\n", "!!python/object:object {}", "x: &x [*x]"):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "form.yml"
                path.write_text(contents)
                with self.assertRaises(validator.Invalid):
                    validator.load_yaml(path)

    def test_config_contract(self):
        config = validator.load_yaml(ROOT / ".github/ISSUE_TEMPLATE/config.yml")
        validator.validate_config(config)
        config["blank_issues_enabled"] = True
        with self.assertRaisesRegex(validator.Invalid, "blank issues"):
            validator.validate_config(config)

    def test_pr_template_and_owner_override(self):
        text = (ROOT / ".github/pull_request_template.md").read_text()
        validator.validate_pr(text)
        for heading in ("Closes #", "## What changed", "## How it was verified", "## Owner actions"):
            with self.assertRaises(validator.Invalid):
                validator.validate_pr(text.replace(heading, "missing"))
        owners = (ROOT / ".github/CODEOWNERS").read_text()
        validator.validate_owners(owners)
        for bad in ("* @other\n", owners + "\n/.github/workflows/ @other\n", "* @verbanium\n", owners + "\n*.py\n"):
            with self.assertRaises(validator.Invalid):
                validator.validate_owners(bad)

    def test_owned_file_policy(self):
        validator.validate_entry("README.md", "100644", 10)
        for path, mode, size in (
            (".env", "100644", 1),
            (".github/scripts/key.pem", "100644", 1),
            ("private/toolkit.md", "100644", 1),
            ("README.md", "120000", 1),
            ("README.md", "160000", 1),
            ("README.md", "100644", 262145),
            ("bad\nname.md", "100644", 1),
        ):
            with self.subTest(path=path, mode=mode, size=size):
                with self.assertRaises(validator.Invalid):
                    validator.validate_entry(path, mode, size)

    def test_retired_package_scope(self):
        # Built from parts so this file does not trip the guard it tests.
        retired = "@verbanium" + "/tower"
        for text in ("pnpm --filter @verbanium-lab/tower", "* @verbanium\n", "ops@verbanium.dev"):
            validator.validate_package_scope("docs/reusable-workflows.md", text)
        validator.validate_package_scope("pnpm-lock.yaml", retired)
        for text in ("pnpm --filter " + retired, "/@verbanium" + "\\/tower/"):
            with self.subTest(text=text), self.assertRaisesRegex(validator.Invalid, "retired package scope"):
                validator.validate_package_scope("docs/reusable-workflows.md", text)

    def test_actual_git_index_rejects_unapproved_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            path = Path(tmp) / "private.txt"
            path.write_text("nonsecret fixture")
            subprocess.run(["git", "-C", tmp, "add", "private.txt"], check=True)
            with self.assertRaisesRegex(validator.Invalid, "owned file"):
                validator.validate_files(Path(tmp))

    def test_workflow_cannot_skip_or_weaken_ci(self):
        workflow = validator.load_yaml(ROOT / ".github/workflows/ci.yml")
        validator.validate_workflow(workflow)
        for mutate in (
            lambda w: w.update(on={"pull_request_target": None}),
            lambda w: w.update(on={"pull_request": {"paths": ["*.md"]}, "push": {"branches": ["main"]}}),
            lambda w: w.update(permissions={"contents": "write"}),
            lambda w: w["jobs"].update(dummy={}),
            lambda w: w["jobs"]["ci"].update({"if": "false"}),
            lambda w: w["jobs"]["ci"].update({"continue-on-error": True}),
            lambda w: w["jobs"]["ci"]["steps"][-1].update({"if": "false"}),
            lambda w: w["jobs"]["ci"]["steps"][-1].update(run="true"),
            lambda w: w["jobs"]["ci"]["steps"][0].update(uses="actions/checkout@main"),
            lambda w: w["jobs"]["ci"]["steps"][0]["with"].update({"persist-credentials": True}),
        ):
            bad = copy.deepcopy(workflow)
            mutate(bad)
            with self.subTest(workflow=bad):
                with self.assertRaises(validator.Invalid):
                    validator.validate_workflow(bad)

    def reusable(self, kind):
        name = {'image': 'image', 'cleanup': 'ghcr-cleanup', 'deployed': 'deployed-tag',
                'release': 'release', 'notify': 'release-notify', 'status': 'status',
                'deploy': 'deploy-coolify', 'merge': 'release-pr-merge', 'automerge': 'risk-low-automerge',
                'browser': 'browser'}[kind]
        workflow = validator.load_yaml(ROOT / f'.github/workflows/{name}.yml')
        # Synthetic pinned references isolate boundary rejection tests from the offline pin gate.
        for job in workflow['jobs'].values():
            for step in job.get('steps', []):
                if 'uses' in step:
                    step['uses'] = step['uses'].split('@')[0] + '@' + 'a' * 40
        validator.validate_reusable(workflow, kind)
        return workflow

    def test_reusable_rejects_unpinned_actions_and_interpolation(self):
        for kind in ('image', 'cleanup', 'deployed', 'release', 'notify', 'status', 'deploy', 'browser'):
            workflow = self.reusable(kind)
            for job in workflow['jobs'].values():
                for step in job.get('steps', []):
                    if 'uses' in step:
                        original = step['uses']
                        step['uses'] = original.split('@')[0] + '@v1'
                        with self.assertRaisesRegex(validator.Invalid, 'pinned approved'):
                            validator.validate_reusable(workflow, kind)
                        step['uses'] = original
            first = next(iter(workflow['jobs'].values()))['steps'][0]
            first['run'] = 'echo "${{ inputs.untrusted }}"'
            with self.assertRaisesRegex(validator.Invalid, 'through env'):
                validator.validate_reusable(workflow, kind)

    def test_reusable_runner_input_contract(self):
        kinds = ('image', 'cleanup', 'deployed', 'release', 'notify', 'status', 'deploy', 'merge', 'automerge',
                 'browser')
        for kind in kinds:
            workflow = self.reusable(kind)
            runner = workflow[True]['workflow_call']['inputs']['runs-on']
            self.assertEqual((runner['type'], runner['default']), ('string', 'ubuntu-24.04'))
            job = next(iter(workflow['jobs']))

            def drop(w):
                del w[True]['workflow_call']['inputs']['runs-on']

            for mutate in (
                drop,
                lambda w: w[True]['workflow_call']['inputs']['runs-on'].update(default='vl-light'),
                lambda w: w[True]['workflow_call']['inputs']['runs-on'].update(required=True),
                lambda w: w[True]['workflow_call']['inputs']['runs-on'].update(type='boolean'),
                lambda w: w['jobs'][job].update({'runs-on': 'ubuntu-24.04'}),
                lambda w: w['jobs'][job].update({'runs-on': 'self-hosted'}),
                lambda w: w['jobs'][job].pop('runs-on'),
                lambda w: w['jobs'][job]['steps'][-1].update(env={'LABEL': '${{ inputs.runs-on }}'}),
            ):
                bad = copy.deepcopy(workflow)
                mutate(bad)
                with self.subTest(kind=kind, workflow=bad), self.assertRaises(validator.Invalid):
                    validator.validate_reusable(bad, kind)

    def test_image_runner_cache_and_login_rejections(self):
        def step(workflow, job, name):
            return next(s for s in workflow['jobs'][job]['steps'] if s.get('name') == name)

        def build_push(workflow, job):
            return next(s for s in workflow['jobs'][job]['steps']
                        if s.get('uses', '').startswith('docker/build-push-action@'))

        emulation = 'Require aarch64 emulation on non-arm64 runners'
        for mutate in (
            lambda w: w[True]['workflow_call']['inputs']['runs-on-arm64'].update(default='ubuntu-24.04'),
            lambda w: w[True]['workflow_call']['inputs'].pop('runs-on-arm64'),
            lambda w: w['jobs']['push'].update({'runs-on': '${{ inputs.runs-on }}'}),
            lambda w: w['jobs']['plan']['steps'][0]['env'].pop('RUNS_ON_ARM64'),
            lambda w: w['jobs']['plan']['steps'][0].update(
                run=w['jobs']['plan']['steps'][0]['run'].replace("'ubuntu-24.04' if fork else ", '')),
            lambda w: w['jobs']['plan']['outputs'].pop('fork'),
            lambda w: build_push(w, 'push')['with'].update({'cache-to': "${{ inputs.push-mode == 'main' && "
                                                            "'type=registry,ref=ghcr.io/x:buildcache,mode=max' || '' }}"}),
            lambda w: build_push(w, 'push')['with'].update({'cache-from': 'type=gha'}),
            lambda w: build_push(w, 'build')['with'].update({'cache-from': 'type=registry,ref=ghcr.io/other:buildcache'}),
            lambda w: step(w, 'build', 'Log in to GHCR to read the build cache').pop('if'),
            lambda w: step(w, 'push', 'Log in to GHCR').update({'if': '${{ false }}'}),
            lambda w: step(w, 'push', 'Log in to GHCR')['env'].update(GH_TOKEN='${{ secrets.GHCR_TOKEN }}'),
            lambda w: w['jobs']['build']['steps'].pop(),
            lambda w: w['jobs']['merge']['steps'][-1].pop('if'),
            lambda w: step(w, 'push', emulation).update({'if': "${{ matrix.arch == 'arm64' }}"}),
            lambda w: step(w, 'build', emulation).update(run='true'),
            lambda w: w['jobs']['push']['steps'].remove(step(w, 'push', emulation)),
            lambda w: build_push(w, 'push').update({'if': "${{ github.event_name == 'push' }}"}),
        ):
            workflow = self.reusable('image')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'image')

    def test_image_credential_and_event_rejections(self):
        for mutate in (
            lambda w: w.update(on={'pull_request_target': None}),
            lambda w: w.update(permissions={'contents': 'read'}),
            lambda w: w['jobs']['plan'].update(permissions={'packages': 'write'}),
            lambda w: w['jobs']['build'].update(permissions={'contents': 'read', 'packages': 'write'}),
            lambda w: w['jobs']['push'].update({'if': '${{ true }}'}),
            lambda w: w['jobs']['merge'].update(needs=['plan']),
            lambda w: w['jobs']['push']['steps'][0]['with'].update({'persist-credentials': True}),
        ):
            workflow = self.reusable('image')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'image')

    def test_image_cache_and_attachment_rejections(self):
        for job, key, value in (('build', 'push', True), ('build', 'cache-to', 'type=gha'),
                                ('push', 'cache-to', 'type=gha'), ('push', 'sbom', False),
                                ('push', 'provenance', False), ('push', 'outputs', 'type=image,push=true')):
            workflow = self.reusable('image')
            step = next(s for s in workflow['jobs'][job]['steps']
                        if s.get('uses', '').startswith('docker/build-push-action@'))
            step['with'][key] = value
            with self.subTest(job=job, key=key), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'image')

    def test_image_build_args_boundary_rejections(self):
        def build_step(workflow, job):
            return next(s for s in workflow['jobs'][job]['steps']
                        if s.get('uses', '').startswith('docker/build-push-action@'))

        for mutate in (
            lambda w: build_step(w, 'build')['with'].update({'build-args': '${{ inputs.build-args }}'}),
            lambda w: build_step(w, 'push')['with'].update({'build-args': '${{ inputs.build-args }}'}),
            lambda w: build_step(w, 'push')['with'].update({'build-args': 'KEY=${{ secrets.TOKEN }}'}),
            lambda w: build_step(w, 'push')['with'].pop('build-args'),
            lambda w: w['jobs']['push']['steps'][0].update(run='echo "${{ inputs.build-args }}"'),
            lambda w: w['jobs']['push']['steps'][0].update(env={'ARGS': '${{ inputs.build-args }}'}),
            lambda w: w['jobs']['merge'].update({'if': "${{ inputs.build-args != '' }}"}),
            lambda w: w['jobs']['push']['steps'][0].update(
                {'with': {'persist-credentials': False, 'build-args': 'KEY=value'}}),
            lambda w: w['jobs']['plan']['steps'][0]['env'].update(BUILD_ARGS='KEY=value'),
            lambda w: w['jobs']['plan']['steps'][0]['env'].pop('BUILD_ARGS'),
            lambda w: w['jobs']['plan']['outputs'].pop('build-args'),
            lambda w: w[True]['workflow_call']['inputs']['build-args'].update(default='KEY=value'),
            lambda w: w[True]['workflow_call']['inputs']['build-args'].update(required=True),
            lambda w: w[True]['workflow_call']['inputs']['build-args'].update(type='boolean'),
        ):
            workflow = self.reusable('image')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'image')

    def test_image_npm_auth_is_optional_and_default_off(self):
        workflow = self.reusable('image')
        auth = workflow[True]['workflow_call']['inputs']['npm-registry-auth']
        for change in ({'default': True}, {'default': 'false'}, {'type': 'string'}, {'required': True}):
            bad = copy.deepcopy(workflow)
            bad[True]['workflow_call']['inputs']['npm-registry-auth'] = {**auth, **change}
            with self.subTest(change=change), self.assertRaisesRegex(validator.Invalid, 'default-off'):
                validator.validate_reusable(bad, 'image')
        del workflow[True]['workflow_call']['inputs']['npm-registry-auth']
        with self.assertRaisesRegex(validator.Invalid, 'default-off'):
            validator.validate_reusable(workflow, 'image')

    def test_image_npm_token_cannot_become_a_build_argument(self):
        for job in ('build', 'push'):
            for key, value in (
                ('build-args', 'NODE_AUTH_TOKEN=${{ secrets.GITHUB_TOKEN }}'),
                ('build-args', "${{ inputs.npm-registry-auth && format('NPM_TOKEN={0}', github.token) || '' }}"),
                ('secrets', 'npm_token=${{ github.token }}'),
                ('secrets', 'npm_token=${{ secrets.OTHER_TOKEN }}'),
                ('secrets', ''),
                ('secret-envs', 'npm_token=NODE_AUTH_TOKEN'),
                ('secret-files', 'npm_token=.npmrc'),
            ):
                workflow = self.reusable('image')
                step = next(s for s in workflow['jobs'][job]['steps']
                            if s.get('uses', '').startswith('docker/build-push-action@'))
                step['with'][key] = value
                with self.subTest(job=job, key=key, value=value), self.assertRaises(validator.Invalid):
                    validator.validate_reusable(workflow, 'image')

    def test_cleanup_default_and_retention_rejections(self):
        for mutate in (
            lambda w: w[True]['workflow_call']['inputs']['dry-run'].update(default=False),
            lambda w: w['jobs']['cleanup'].update({'if': '${{ true }}'}),
            lambda w: w['jobs']['cleanup'].update(permissions={'contents': 'write', 'packages': 'write'}),
            lambda w: w['jobs']['cleanup']['steps'][1]['with'].update({'dry-run': False}),
            lambda w: w['jobs']['cleanup']['steps'][1]['with'].update(validate=False),
            lambda w: w['jobs']['cleanup']['steps'][1]['with'].update({'older-than': '1 day'}),
            lambda w: w['jobs']['cleanup']['steps'][2]['with'].update({'exclude-tags': ''}),
        ):
            workflow = self.reusable('cleanup')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'cleanup')

    def test_deployed_tag_boundary_rejections(self):
        for mutate in (
            lambda w: w.update(on={'pull_request_target': None}),
            lambda w: w.update(permissions={'contents': 'read'}),
            lambda w: w['jobs']['tag'].update(permissions={'contents': 'read', 'packages': 'write'}),
            lambda w: w['jobs']['tag'].update(permissions={'packages': 'write', 'deployments': 'write'}),
            lambda w: w['jobs']['tag'].update({'if': '${{ true }}'}),
            lambda w: w['jobs']['tag'].update({'continue-on-error': True}),
            lambda w: w['jobs']['tag']['steps'][0].update({'if': '${{ false }}'}),
            lambda w: w['jobs']['tag']['steps'][0]['env'].update(IMAGE='ghcr.io/verbanium-lab/x'),
            lambda w: w['jobs']['tag']['steps'][0]['env'].pop('DIGEST'),
            lambda w: w['jobs']['tag']['steps'][4]['env'].update(DIGEST='${{ inputs.digest }}'),
            lambda w: w['jobs']['tag']['steps'][4].update(run='docker pull "$IMAGE@$DIGEST"'),
            lambda w: w['jobs']['tag']['steps'].insert(0, {'run': 'true'}),
            lambda w: w[True]['workflow_call'].update(secrets={'token': {'required': False}}),
            lambda w: w[True]['workflow_call']['inputs'].pop('env'),
            lambda w: w[True]['workflow_call']['inputs']['env'].update(default='prod'),
            lambda w: w[True]['workflow_call']['inputs']['digest'].update(required=False),
        ):
            workflow = self.reusable('deployed')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'deployed')

    def test_status_boundary_rejections(self):
        for mutate in (
            lambda w: w.update(on={'pull_request_target': None}),
            lambda w: w.update(permissions={'contents': 'read'}),
            lambda w: w['jobs']['status'].update(permissions={'contents': 'write', 'packages': 'write'}),
            lambda w: w['jobs']['status'].update(permissions={'contents': 'write', 'deployments': 'read'}),
            lambda w: w[True]['workflow_call']['inputs'].pop('apps'),
            lambda w: w[True]['workflow_call']['inputs']['coverage-artifact'].update(required=True),
            lambda w: w['jobs']['status']['steps'].pop(1),
        ):
            workflow = self.reusable('status')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'status')


    def test_browser_boundary_rejections(self):
        self.assertIsNone(validator.validate_reusable(self.reusable('browser'), 'browser'))

        def step(workflow, job, name):
            return next(s for s in workflow['jobs'][job]['steps'] if s.get('name') == name)

        def tag_step(workflow):
            return next(s for s in workflow['jobs']['image']['steps'] if s.get('id') == 'tag')

        def inputs(workflow):
            return workflow[True]['workflow_call']['inputs']

        for mutate in (
            lambda w: w['jobs']['browser']['container'].update(options='--ipc=host'),
            lambda w: w['jobs']['browser']['container'].update(options='--init'),
            lambda w: w['jobs']['browser']['container'].update(image='mcr.microsoft.com/playwright:v1.0.0-noble'),
            lambda w: w['jobs']['browser'].pop('container'),
            lambda w: w['jobs']['image'].update(container={'image': 'ubuntu:24.04'}),
            lambda w: w['jobs']['browser'].update(needs=[]),
            lambda w: w['jobs']['browser']['services']['postgres'].update(ports=['5432:5432']),
            lambda w: w['jobs']['browser']['services']['postgres'].update(image='postgres:18'),
            lambda w: w['jobs']['browser'].update({'timeout-minutes': 30}),
            lambda w: w['jobs']['image'].update({'timeout-minutes': 60}),
            lambda w: w['jobs']['browser']['permissions'].update(contents='write'),
            lambda w: w['jobs']['image']['permissions'].update({'id-token': 'write'}),
            lambda w: tag_step(w).update(run=tag_step(w)['run'].replace('-noble$', '-noble')),
            lambda w: tag_step(w).update(run=tag_step(w)['run'].replace('mcr\\.microsoft\\.com/playwright:v', '.*:v')),
            lambda w: step(w, 'browser', 'Check the inputs').update(env={'TOKEN': '${{ secrets.npm-token }}'}),
            lambda w: step(w, 'browser', 'Stub-backend suite').update(
                env={'COMMAND': '${{ inputs.stub-command }}', 'TOKEN': '${{ github.token }}'}),
            lambda w: step(w, 'browser', 'Install dependencies')['env'].update(NODE_AUTH_TOKEN='${{ secrets.other }}'),
            lambda w: step(w, 'image', 'Install the browser-testing package').update(
                run='pnpm install --filter "$PACKAGE_FILTER"'),
            lambda w: step(w, 'browser', 'Full-stack suite').update(run='bash -c "$COMMAND"'),
            lambda w: step(w, 'browser', 'Stub-backend suite').update(run='echo "${{ inputs.stub-command }}"'),
            lambda w: inputs(w).pop('stack-command'),
            lambda w: inputs(w).update({'extra': {'type': 'string'}}),
            lambda w: inputs(w)['package-filter'].update(required=False),
            lambda w: inputs(w)['postgres'].update(default=True),
            lambda w: inputs(w)['timeout-minutes'].update(default=120),
            lambda w: inputs(w)['timeout-minutes'].update(type='string'),
            lambda w: w[True]['workflow_call'].update(secrets={'npm-token': {'required': True}}),
            lambda w: w[True]['workflow_call'].update(secrets={'npm-token': {}, 'other': {}}),
            lambda w: w[True]['workflow_call'].pop('secrets'),
        ):
            workflow = self.reusable('browser')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'browser')

    def test_browser_caller_example_matches_the_workflow(self):
        import re
        import yaml
        section = (ROOT / 'docs/reusable-workflows.md').read_text().split('\n## Browser suites\n', 1)[1]
        blocks = [b for b in re.findall(r'```yaml\n(.*?)```', section, re.DOTALL) if '/browser.yml@' in b]
        self.assertEqual(len(blocks), 1)
        calls = [j for j in yaml.safe_load(blocks[0])['jobs'].values() if '/browser.yml@' in j['uses']]
        self.assertEqual(len(calls), 2)
        declared = self.reusable('browser')[True]['workflow_call']
        required = {name for name, field in declared['inputs'].items() if field.get('required')}
        for job in calls:
            self.assertLessEqual(set(job['with']), set(declared['inputs']))
            self.assertLessEqual(required, set(job['with']))
            self.assertLessEqual(set(job.get('secrets', {})), set(declared['secrets']))
            self.assertEqual(job['permissions'], {'contents': 'read', 'packages': 'read'})

    def test_risk_low_automerge_boundary_rejections(self):
        self.assertIsNone(validator.validate_reusable(self.reusable('automerge'), 'automerge'))
        def strip_auto(w):
            step = w['jobs']['gate']['steps'][-1]
            step['run'] = step['run'].replace('"merge_method=squash"', '')
        def strip_veto(w):
            step = w['jobs']['gate']['steps'][-1]
            step['run'] = step['run'].replace('CHANGES_REQUESTED', '')
        def strip_decide(w):
            step = w['jobs']['gate']['steps'][-1]
            step['run'] = step['run'].replace('from risk_low_automerge import decide', '')
        def add_rest(w):
            step = w['jobs']['gate']['steps'][-1]
            step['run'] = step['run'] + ' gh pr merge --auto'
        def bad_gate_ref_checkout(w):
            checkout = next(s for s in w['jobs']['gate']['steps'] if s.get('uses', '').startswith('actions/checkout@'))
            checkout['with']['ref'] = '${{ github.workflow_sha }}'
        for mutate in (
            lambda w: w.update(on={'pull_request_target': None}),
            lambda w: w['jobs']['gate'].update(permissions={'contents': 'write'}),
            lambda w: w['jobs']['gate'].pop('environment'),
            lambda w: w[True]['workflow_call']['secrets'].update(EXTRA={'required': False}),
            lambda w: w[True]['workflow_call']['inputs'].pop('gate-ref'),
            bad_gate_ref_checkout,
            strip_auto,
            strip_veto,
            strip_decide,
            add_rest,
        ):
            workflow = self.reusable('automerge')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'automerge')


    def test_release_pr_merge_boundary_rejections(self):
        self.assertIsNone(validator.validate_reusable(self.reusable('merge'), 'merge'))
        def strip(needle):
            def mutate(w):
                step = w['jobs']['merge']['steps'][-1]
                step['run'] = step['run'].replace(needle, '')
            return mutate
        for mutate in (
            lambda w: w.update(on={'pull_request_target': None}),
            lambda w: w['jobs']['merge'].update(permissions={'contents': 'write'}),
            lambda w: w['jobs']['merge'].update(permissions={'checks': 'read', 'contents': 'write'}),
            lambda w: w['jobs']['merge']['steps'][-1]['env'].update(CHECKS_TOKEN='${{ steps.app.outputs.token }}'),
            lambda w: w['jobs']['merge']['steps'][-1].update(run=w['jobs']['merge']['steps'][-1]['run'] + ' --auto'),
            lambda w: w['jobs']['merge'].pop('environment'),
            lambda w: w[True]['workflow_call']['secrets'].update(EXTRA={'required': False}),
            lambda w: w['jobs']['merge']['steps'][1]['with'].update({'permission-administration': 'write'}),
            lambda w: w['jobs']['merge']['steps'][0].update(env={'CLIENT_ID': 'x'}),
            lambda w: w['jobs']['merge']['steps'][0].update(
                run=w['jobs']['merge']['steps'][0]['run'].replace('workflow_run', 'pull_request_target')),
            strip('f"sha={sha}"'), strip('"merge_method=squash"'), strip('ACTIONS_APP_ID = 15368'),
            strip('"conclusion") != "success"'), strip('verbanium-ci[bot]'),
            strip('release-please--branches--main'), strip('VERSION_LINE'),
            strip('os.environ.get("RELEASE_MODE") == "on-request"'), strip('release_request(closed, repo, HEAD, contained)'),
            strip('CHECKBOX = "- [x] " + LABEL'), strip('os.environ.get("CHECKBOX_LABEL")'),
            lambda w: w[True]['workflow_call']['inputs'].pop('checkbox-label'),
            lambda w: w[True]['workflow_call']['inputs']['checkbox-label'].update(default='other'),
            lambda w: w['jobs']['merge']['steps'][-1]['env'].pop('CHECKBOX_LABEL'),
            lambda w: w['jobs']['merge']['steps'][0]['env'].pop('CHECKBOX_LABEL'),
            lambda w: w[True]['workflow_call']['inputs']['release-mode'].update(default='never'),
            lambda w: w[True]['workflow_call']['inputs']['release-mode'].update(required=True),
            lambda w: w[True]['workflow_call']['inputs'].pop('release-mode'),
            lambda w: w['jobs']['merge']['steps'][1].pop('if'),
            lambda w: w['jobs']['merge']['steps'][-1].pop('if'),
            lambda w: w['jobs']['merge']['steps'][-1]['env'].pop('RELEASE_MODE'),
            lambda w: w['jobs']['merge']['steps'][0]['env'].pop('RELEASE_MODE'),
            lambda w: w['jobs']['merge']['steps'][0].update(
                run=w['jobs']['merge']['steps'][0]['run'].replace('(always|on-request|never)', '.*')),
        ):
            workflow = self.reusable('merge')
            mutate(workflow)
            with self.subTest(workflow=workflow), self.assertRaises(validator.Invalid):
                validator.validate_reusable(workflow, 'merge')

    def test_secret_fixture_is_rejected_and_redacted(self):
        # Construct a recognizable, deliberately fake token only in a temporary file.
        token = "ghp" + "_" + "".join(random.Random(42).choices(string.ascii_letters + string.digits, k=36))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "example.txt").write_text("token = " + token)
            result = subprocess.run(
                ["gitleaks", "dir", "--redact=100", "--no-banner", "--verbose", "--exit-code=17", tmp],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 17, "synthetic token must fail the scan")
            self.assertNotIn(token, result.stdout + result.stderr)
            self.assertIn("REDACTED", result.stdout + result.stderr)

    def test_actual_scan_commands_reject_inline_suppression(self):
        token = "ghp" + "_" + "".join(random.Random(42).choices(string.ascii_letters + string.digits, k=36))
        commands = [shlex.split(line) for line in (ROOT / ".github/scripts/check.sh").read_text().splitlines()
                    if line.startswith("gitleaks ")]
        self.assertEqual([command[1] for command in commands], ["dir", "git"])
        with tempfile.TemporaryDirectory() as tmp:
            # No real credential or global identity is used by this disposable Git fixture.
            env = dict(os.environ, GIT_AUTHOR_NAME="CI Fixture", GIT_COMMITTER_NAME="CI Fixture",
                       GIT_AUTHOR_EMAIL="ci@example.test", GIT_COMMITTER_EMAIL="ci@example.test",
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            subprocess.run(["git", "init", "-q", tmp], check=True, env=env)
            (Path(tmp) / "example.txt").write_text("token = " + token + " # gitleaks:allow\n")
            subprocess.run(["git", "-C", tmp, "add", "example.txt"], check=True, env=env)
            subprocess.run(["git", "-C", tmp, "commit", "-qm", "synthetic fixture"], check=True, env=env)
            for command in commands:
                command = [tmp if part == "$snapshot" else part for part in command]
                with self.subTest(scan=command[1]):
                    result = subprocess.run(command, cwd=tmp, env=env, capture_output=True, text=True, check=False)
                    self.assertEqual(result.returncode, 1, "production scan must reject inline suppression")
                    self.assertNotIn(token, result.stdout + result.stderr)


class NotifyBoundaryTests(unittest.TestCase):
    def test_notify_rejects_wider_boundaries(self):
        base = validator.load_yaml(ROOT / '.github/workflows/release-notify.yml')
        validator.validate_reusable(copy.deepcopy(base), 'notify')
        for mutate in (
            lambda w: w['jobs']['notify'].update(permissions={'contents': 'write'}),
            lambda w: w[True]['workflow_call']['inputs'].update(extra={'type': 'string'}),
            lambda w: w[True]['workflow_call']['secrets']['TELEGRAM_RELEASES_BOT_TOKEN'].update(required=True),
            lambda w: w['jobs']['notify']['steps'][1].update(uses='actions/checkout@' + 'a' * 40),
            lambda w: w['jobs']['notify']['steps'][1].update(run='gh release create x'),
        ):
            bad = copy.deepcopy(base)
            mutate(bad)
            with self.subTest(workflow=bad):
                with self.assertRaises(validator.Invalid):
                    validator.validate_reusable(bad, 'notify')


VERIFY = 'Deploy the digest in Coolify and wait for the live build'
STARTED = 'Mark the deployment record in progress'
SUCCESS = 'Mark the deployment record successful'
FAILED = 'Mark the deployment record failed'


def deploy_step(workflow, name):
    return next(s for s in workflow['jobs']['deploy']['steps'] if s.get('name') == name)


class DeployBoundaryTests(unittest.TestCase):
    def test_shared_retag_boundary_rejections(self):
        for kind, job_name in [('deploy', 'deploy'), ('deployed', 'tag')]:
            path = 'deploy-coolify' if kind == 'deploy' else 'deployed-tag'
            base = validator.load_yaml(ROOT / f'.github/workflows/{path}.yml')

            def step(workflow, name):
                return next(s for s in workflow['jobs'][job_name]['steps'] if s.get('name') == name)

            for mutate in (
                lambda w: step(w, 'Check out retag script')['with'].update(ref='${{ github.workflow_sha }}'),
                lambda w: step(w, 'Check out retag script')['with'].update(repository='${{ github.repository }}'),
                lambda w: step(w, 'Check out retag script')['with'].update({'sparse-checkout': '.'}),
                lambda w: step(w, 'Check out retag script')['with'].update({'persist-credentials': True}),
                lambda w: step(w, 'Retag the deployed digest and verify').update({'if': '${{ always() }}'}),
                lambda w: step(w, 'Retag the deployed digest and verify').update({'continue-on-error': True}),
                lambda w: step(w, 'Retag the deployed digest and verify').update(run='docker pull "$IMAGE@$DIGEST"'),
                lambda w: step(w, 'Retag the deployed digest and verify')['env'].update(TAG='deployed-prod'),
                lambda w: step(w, 'Log in to GHCR')['env'].update(GH_TOKEN='${{ secrets.EXTRA_TOKEN }}'),
            ):
                bad = copy.deepcopy(base)
                mutate(bad)
                with self.subTest(kind=kind, workflow=bad), self.assertRaises(validator.Invalid):
                    validator.validate_reusable(bad, kind)

    def test_deploy_requires_tag_after_live_verification(self):
        base = validator.load_yaml(ROOT / '.github/workflows/deploy-coolify.yml')

        def retag_first(w):
            steps = w['jobs']['deploy']['steps']
            steps.insert(1, steps.pop(next(i for i, s in enumerate(steps) if s.get('name') == 'Retag the deployed digest and verify')))

        for mutate in (
            retag_first,
            lambda w: w[True]['workflow_call']['inputs']['env'].update(default='dev'),
            lambda w: w['jobs']['plan']['outputs'].pop('tag'),
            lambda w: w['jobs']['deploy'].update({'if': '${{ always() }}'}),
            lambda w: w['jobs']['deploy']['concurrency'].update(group='unrelated'),
            lambda w: w['jobs']['plan'].update(permissions={'packages': 'write'}),
            lambda w: w['jobs']['record'].update(permissions={'packages': 'write'}),
            lambda w: deploy_step(w, VERIFY).update({'if': '${{ false }}'}),
            lambda w: deploy_step(w, VERIFY).update(run='echo skip verification'),
        ):
            bad = copy.deepcopy(base)
            mutate(bad)
            with self.subTest(workflow=bad), self.assertRaises(validator.Invalid):
                validator.validate_reusable(bad, 'deploy')

    def test_deploy_rejects_wider_boundaries(self):
        base = validator.load_yaml(ROOT / '.github/workflows/deploy-coolify.yml')
        validator.validate_reusable(copy.deepcopy(base), 'deploy')
        for mutate in (
            lambda w: w['jobs']['deploy'].update(permissions={'id-token': 'write', 'contents': 'write'}),
            lambda w: w['jobs']['record'].update(permissions={'deployments': 'write'}),
            lambda w: w['jobs']['plan'].update(environment='production'),
            lambda w: w[True]['workflow_call']['secrets'].update(EXTRA_TOKEN={'required': False}),
            lambda w: w[True]['workflow_call']['secrets']['COOLIFY_DEPLOY_TOKEN'].update(required=True),
            lambda w: w[True]['workflow_call']['secrets']['VERBANIUM_CI_PRIVATE_KEY'].update(required=True),
            lambda w: w[True]['workflow_call']['inputs'].update(extra={'type': 'string'}),
            lambda w: w[True]['workflow_call']['inputs']['environment'].update(default='staging'),
            lambda w: w['jobs']['deploy']['concurrency'].update({'cancel-in-progress': True}),
            lambda w: deploy_step(w, VERIFY)['env'].update(APP_UUID='${{ inputs.coolify-app-uuid }}'),
            lambda w: w['jobs']['plan']['steps'][0]['env'].update(TOKEN='${{ secrets.COOLIFY_DEPLOY_TOKEN }}'),
            lambda w: w['jobs']['record']['steps'][1]['env'].update(TOKEN='${{ secrets.COOLIFY_DEPLOY_TOKEN }}'),
            lambda w: deploy_step(w, 'Join the tailnet (ephemeral, tag:ci)')['with'].update(tags='tag:admin'),
            lambda w: w['jobs']['deploy']['steps'].pop(0),
            lambda w: w['jobs']['deploy']['steps'][0]['env'].pop('TS_AUDIENCE'),
            lambda w: w['jobs']['deploy']['steps'][0].update(run='echo ok'),
            lambda w: w['jobs']['plan']['steps'][0].update(run='echo ok'),
        ):
            bad = copy.deepcopy(base)
            mutate(bad)
            with self.subTest(workflow=bad):
                with self.assertRaises(validator.Invalid):
                    validator.validate_reusable(bad, 'deploy')

    def test_deploy_posts_every_status_to_the_one_record(self):
        base = validator.load_yaml(ROOT / '.github/workflows/deploy-coolify.yml')
        jobs = base['jobs']
        self.assertEqual(jobs['deploy']['environment'],
                         {'name': '${{ needs.plan.outputs.environment }}', 'deployment': False})
        self.assertEqual(jobs['record']['outputs'], {'deployment-id': '${{ steps.create.outputs.id }}'})
        target = {'GH_TOKEN': '${{ steps.app.outputs.token }}', 'DEPLOYMENT_ID': '${{ needs.record.outputs.deployment-id }}'}
        for name, state in ((STARTED, 'in_progress'), (SUCCESS, 'success'), (FAILED, 'failure')):
            with self.subTest(name=name):
                step = deploy_step(base, name)
                self.assertEqual({k: step['env'][k] for k in target}, target)
                self.assertIn('state=' + state, step['run'])
        self.assertEqual(deploy_step(base, FAILED)['if'], '${{ failure() || cancelled() }}')

        def move(name, before):
            steps = base_copy['jobs']['deploy']['steps']
            step = steps.pop(next(i for i, s in enumerate(steps) if s.get('name') == name))
            steps.insert(next(i for i, s in enumerate(steps) if s.get('name') == before), step)

        for mutate in (
            lambda w: w['jobs']['deploy']['environment'].pop('deployment'),
            lambda w: w['jobs']['deploy']['environment'].update(deployment=True),
            lambda w: w['jobs']['record'].pop('outputs'),
            lambda w: deploy_step(w, STARTED)['env'].update(DEPLOYMENT_ID='${{ needs.plan.outputs.app }}'),
            lambda w: deploy_step(w, SUCCESS)['env'].update(GH_TOKEN='${{ github.token }}'),
            lambda w: deploy_step(w, SUCCESS).update(run=deploy_step(w, SUCCESS)['run'].replace("'-F', 'auto_inactive=false'", '')),
            lambda w: deploy_step(w, SUCCESS).update(run=deploy_step(w, SUCCESS)['run'].replace('inactivate_older(', 'skip(')),
            lambda w: deploy_step(w, SUCCESS)['env'].pop('SITE_URL'),
            lambda w: deploy_step(w, FAILED).update({'if': '${{ always() }}'}),
            lambda w: deploy_step(w, FAILED).pop('if'),
            lambda w: deploy_step(w, STARTED).update({'if': '${{ false }}'}),
            lambda w: deploy_step(w, SUCCESS).update({'continue-on-error': True, 'if': '${{ always() }}'}),
            lambda w: next(s for s in w['jobs']['deploy']['steps'] if s.get('id') == 'app')['with'].update(
                {'permission-contents': 'write'}),
            lambda w: w['jobs']['deploy']['steps'].remove(deploy_step(w, STARTED)),
            lambda w: move(SUCCESS, 'Check out retag script'),
            lambda w: move(STARTED, 'Deploy the digest in Coolify and wait for the live build'),
            lambda w: move(FAILED, 'Log out of GHCR'),
        ):
            base_copy = copy.deepcopy(base)
            mutate(base_copy)
            with self.subTest(workflow=base_copy), self.assertRaises(validator.Invalid):
                validator.validate_reusable(base_copy, 'deploy')

    def test_deployed_tag_success_keeps_other_apps_active(self):
        base = validator.load_yaml(ROOT / '.github/workflows/deployed-tag.yml')
        validator.validate_reusable(copy.deepcopy(base), 'deployed')
        for old, new in (("'-F', 'auto_inactive=false'", ''), ('inactivate_older(', 'skip(')):
            bad = copy.deepcopy(base)
            record = next(s for s in bad['jobs']['tag']['steps'] if s.get('name') == 'Record GitHub Deployment')
            record['run'] = record['run'].replace(old, new)
            with self.subTest(old=old), self.assertRaises(validator.Invalid):
                validator.validate_reusable(bad, 'deployed')


if __name__ == "__main__":
    unittest.main()
