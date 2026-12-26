"""Settings translations over current account and plain-file owners."""
from __future__ import annotations

from .user_paths import state_directory, stamp_test_write

import inspect
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import re
import threading
from urllib.parse import quote
from urllib.error import HTTPError


_ROUTER_LOCK = threading.RLock()
_ACCOUNT_FILE_LOCK = threading.RLock()


def router_settings_path():
    return state_directory() / 'settings' / 'router.json'


def read_router_settings():
    from .model_router import DEFAULT_FREE_ROUTE, LM_STUDIO_BASE, _OPENROUTER_FREE_MODELS_DEFAULT
    from .agent_work import PERSONAL, REDACTION_LEVELS
    from .host_addin_retarget import ADDRESSES_MARK
    as_written = router_settings_path().with_name(ADDRESSES_MARK).exists()  # Setup: this PC's app never masked them
    defaults = {'default_model': DEFAULT_FREE_ROUTE,
                'fallback_models': ['openrouter/' + model for model in _OPENROUTER_FREE_MODELS_DEFAULT], 'free_first': True,
                'providers': {'openrouter': {'credential': 'wcm://ArchHub/openrouter', 'enabled': True}},
                'agents': {},
                'generation': {'max_tokens': 900, 'temperature': 0.0, 'top_p': 1.0},
                'local_base_url': LM_STUDIO_BASE,
                'redaction': REDACTION_LEVELS[1] if as_written else PERSONAL}
    try:
        path = router_settings_path()
        if path.stat().st_size > 65536:
            raise ValueError('Router settings exceed 64 KiB.')
        values = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return defaults
    except (OSError, ValueError):
        raise ValueError('Router settings could not be read.') from None
    if type(values) is not dict:
        raise ValueError('Router settings must be an object.')
    values.pop('_test_writer', None)
    legacy = values.pop('providerPreferences', None)
    if legacy is not None:
        values = _migrated_provider_preferences(values, legacy)
    checked = _checked_router_settings({**defaults, **values})
    if legacy is not None:  # the old key leaves the file once; agents[X].model is the one per-agent route
        from .canvas_documents import locked, write_json_atomic
        with _ROUTER_LOCK, locked(path):
            write_json_atomic(path, json.dumps(stamp_test_write(checked), ensure_ascii=False, allow_nan=False))
    return checked


def _migrated_provider_preferences(values, legacy):
    """providerPreferences[X] moves to agents[X].model; a model already set on the agent wins, as it did when routing."""
    if type(legacy) is not dict:
        raise ValueError('Provider preference is invalid.')
    agents = dict(values.get('agents') or {})
    for provider, model in legacy.items():
        if type(provider) is str and type(model) is str and not (agents.get(provider) or {}).get('model'):
            agents[provider] = {**(agents.get(provider) or {}), 'model': model}
    return {**values, 'agents': agents}


def _checked_router_settings(values):
    from .model_router import LM_STUDIO_BASE, LOCAL_BASE_BEING_SAVED, checked_local_base_url, resolve_model_route
    from .agent_work import REDACTION_LEVELS
    allowed = {'default_model', 'fallback_models', 'free_first', 'providers', 'agents', 'generation', 'local_base_url',
               'redaction'}
    if type(values) is not dict or set(values) - allowed or type(values.get('free_first')) is not bool:
        raise ValueError('Router settings require free-first as a Boolean and credential references only.')
    if values.get('redaction', REDACTION_LEVELS[0]) not in REDACTION_LEVELS:
        raise ValueError('Choose a redaction level: ' + ' or '.join(REDACTION_LEVELS) + '.')
    # Checked before any route: an lmstudio/ default would otherwise resolve against the old file.
    values['local_base_url'] = checked_local_base_url(values.get('local_base_url', LM_STUDIO_BASE))
    def route(value, *, free=False):
        if type(value) is not str or len(value) > 200:
            raise ValueError('Choose a free model route.')
        token = LOCAL_BASE_BEING_SAVED.set(values['local_base_url'])  # the value being saved, not the old file's
        try:
            destination = resolve_model_route(value)
        finally:
            LOCAL_BASE_BEING_SAVED.reset(token)
        if free and (destination.family != 'openrouter' or not (destination.model == 'openrouter/free' or destination.model.endswith(':free'))):
            raise ValueError('Choose a free OpenRouter model; paid fallbacks are disabled.')
    route(values['default_model'])
    fallbacks = values['fallback_models']
    if type(fallbacks) is not list or len(fallbacks) > 8:
        raise ValueError('Choose at most eight fallback models.')
    for value in fallbacks:
        route(value)
    providers = values['providers']
    if (type(providers) is not dict or set(providers) != {'openrouter'} or
            type(providers['openrouter']) is not dict or
            set(providers['openrouter']) != {'credential', 'enabled'} or
            providers['openrouter']['credential'] != 'wcm://ArchHub/openrouter' or
            type(providers['openrouter']['enabled']) is not bool):
        raise ValueError('Use the existing OpenRouter Windows credential reference.')
    agents = values['agents']
    if type(agents) is not dict or len(agents) > 64:
        raise ValueError('Agent profiles exceed the router limit.')
    for agent, profile in agents.items():
        if (type(agent) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', agent) or
                type(profile) is not dict or set(profile) - {'model', 'prompt', 'purpose', 'humanOwner',
                    'admins', 'autonomy', 'questionsPerDay', 'memoryScope', 'skillIds', 'routes'} or
                type(profile.get('prompt', '')) is not str or len(profile.get('prompt', '')) > 4096):
            raise ValueError('Use a named agent profile with a model and short prompt.')
        if 'model' in profile:
            route(profile['model'])
        for name in ('purpose', 'humanOwner', 'memoryScope', 'admins'):
            if name in profile and (type(profile[name]) is not str or len(profile[name]) > 4096):
                raise ValueError('Agent profile text is invalid.')
        for name in ('skillIds', 'routes'):
            if name in profile and (type(profile[name]) is not list or len(profile[name]) > 128 or
                    any(type(item) is not str or len(item) > 200 for item in profile[name])):
                raise ValueError('Agent profile list is invalid.')
        if 'questionsPerDay' in profile and (type(profile['questionsPerDay']) is not int or profile['questionsPerDay'] < 0):
            raise ValueError('Questions per day must be a nonnegative integer.')
        autonomy = profile.get('autonomy', {})
        if (type(autonomy) is not dict or set(autonomy) - {'Read', 'Write', 'Send', 'Spend'} or
                any(value not in {'Review all', 'Escalate hard', 'Autonomous'} for value in autonomy.values())):
            raise ValueError('Choose a supported autonomy policy.')
    generation = values['generation']
    if type(generation) is not dict or set(generation) != {'max_tokens', 'temperature', 'top_p'}:
        raise ValueError('Generation settings are invalid.')
    if (type(generation['max_tokens']) is not int or not 1 <= generation['max_tokens'] <= 32000 or
            any(type(generation[key]) not in (int, float) or not math.isfinite(generation[key]) or
                not 0 <= generation[key] <= limit for key, limit in (('temperature', 2), ('top_p', 1)))):
        raise ValueError('Generation settings are outside their allowed range.')
    if len(json.dumps(values, allow_nan=False).encode('utf-8')) > 65536:
        raise ValueError('Router settings exceed 64 KiB.')
    return values


# Only an https picture on Google's image host passes: the Studio's img-src admits exactly that host.
_PICTURE = re.compile(r'https://[a-z0-9-]+\.googleusercontent\.com/[A-Za-z0-9._~/%=+,:@!$&*()-]{1,2000}')


def _account_picture(value):
    return isinstance(value, str) and _PICTURE.fullmatch(value) is not None


class AccountFiles:
    """NOGRAPH: the account's local preferences in one plain owner file instead of graph cells."""

    def __init__(self, path):
        self.path = Path(path)

    def read(self, root):
        try:
            return json.loads(self.path.read_text(encoding='utf-8')).get(root, {})
        except FileNotFoundError:
            return {}

    def write(self, root, values):
        from .canvas_documents import locked
        with _ACCOUNT_FILE_LOCK, locked(self.path):  # read-modify-write across processes
            self._write(root, values)

    def _write(self, root, values):
        from .canvas_documents import write_json_atomic
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            data = {}
        if root.startswith('cached-read:'):
            data = {key: value for key, value in data.items() if not key.startswith('cached-read:')}
        data[root] = values
        encoded = json.dumps(stamp_test_write(data), ensure_ascii=False, allow_nan=False, indent=1)
        if len(encoded.encode('utf-8')) > 65536:
            raise ValueError('Settings exceed 64 KiB. Shorten workspace rules and retry.')
        write_json_atomic(self.path, encoded)


# The one plan vocabulary (the design's words): cloud tier -> label. Every surface shows these labels; the
# labels saved before (Personal/Office/Team) are read as the same tiers.
PLAN_LABELS = {'solo': 'Solo', 'studio': 'Studio', 'firm': 'Firm', 'trial': 'Solo'}
_PLAN_TIERS = {'Solo': 'solo', 'Studio': 'studio', 'Firm': 'firm', 'Personal': 'solo', 'Office': 'studio', 'Team': 'firm'}


def plan_label(value):
    return PLAN_LABELS.get(value) or PLAN_LABELS.get(_PLAN_TIERS.get(value, ''), value)


class CloudRouteUnavailable(ValueError):
    """The pinned cloud does not serve a requested feature."""


class SettingsOwner:
    PUBLIC = ('read', 'updateProfile', 'invitePerson', 'selectFirm', 'setTeamAccess',
              'setBilling', 'refreshBilling', 'prepareCheckout', 'completeCheckout',
              'retryPayment', 'downgradeBilling', 'manageDependency', 'checkDependencies',
              'readWatchGrants', 'inviteWatcher', 'stopWatcher', 'readWatching', 'readWatchedSession',
              'acceptOfficeInvitation', 'declineOfficeInvitation', 'archiveActivity',
              'setWorkspaceRules', 'setGraphWorkspaces', 'ensureDependency',
              'selectDevice', 'grantAccess', 'backUpNow', 'rollBack',
              'readControls', 'exposeSettingsPage', 'setProviderModel', 'disconnectSecret', 'setCompanionState')

    def __init__(self, store, *, cloud=None, dependencies=None, content=None, authentication_context=None,
                 workspace_roots=None, runtime=None):
        self.store = store
        self.runtime = runtime
        self.workspace_roots = workspace_roots
        self.content = content
        self.authentication_context = authentication_context
        self.cloud = cloud or cloud_call
        if dependencies is None:
            from .managed_dependencies import ManagedDependencies
            dependencies = ManagedDependencies()
        self.dependencies = dependencies

    def dispatch(self, function, args):
        if function not in self.PUBLIC or type(args) is not list:
            raise ValueError('Choose a registered Settings command.')
        method = getattr(self, function)
        try:
            inspect.signature(method).bind(*args)
        except TypeError:
            raise ValueError('Settings arguments changed. Refresh this page and retry.') from None
        return method(*args)

    def _account(self):
        me = self.cloud('GET', '/v1/me')
        if not me.get('email') or not me.get('user_id'):
            raise ValueError('Sign in with your browser, then retry.')
        return me, 'account:' + me['user_id']

    def _preferences(self, root):
        return self.store.read(root)

    def _save(self, root, values):
        values = {**self._preferences(root), **values}
        self.store.write(root, values)
        return values

    def _subject(self):
        return self._account()[1]

    def _control_preferences(self):
        return self._preferences(self._subject())

    @staticmethod
    def _provider_id(route):
        from .model_router import resolve_model_route, _CLI_ROUTE_NAME
        destination = resolve_model_route(route)
        if destination.family == 'local-cli':
            assistant = destination.model.split('/', 1)[0]
            return next((id for id, name in _CLI_ROUTE_NAME.items() if name == assistant), '')
        return destination.family

    def _provider_models(self, refresh):
        from .model_catalogue import groups_with_routes, held_model_groups_read_only, live_model_groups, openrouter_configured
        from .model_router import default_cloud_session
        session = default_cloud_session()
        held = (live_model_groups(session, force=True, include_openrouter=openrouter_configured())
                if refresh else held_model_groups_read_only(session))
        payload = groups_with_routes(held or {'groups': []})
        if payload.get('ok') is False:
            raise ValueError('Model catalogue unavailable. Refresh Agents and retry.')
        result = {}
        for group in payload.get('groups', []):
            for item in group.get('items', []):
                route = item.get('routed') or item.get('route')
                if not route:
                    continue
                try:
                    provider = self._provider_id(route)
                except ValueError:
                    continue
                if provider and route not in result.setdefault(provider, []):
                    result[provider].append(route)
        return result

    def setProviderModel(self, id, model):
        """agents[id].model, the one per-agent route; None resets it to the default model. Never touches default_model."""
        if model is not None and (type(model) is not str or self._provider_id(model) != id):
            raise ValueError('Choose a model belonging to this provider.')
        with _ROUTER_LOCK:
            agents = read_router_settings()['agents']
            profile = {k: v for k, v in (agents.get(id) or {}).items() if k != 'model'}
            if model is not None:
                profile['model'] = model
            agents = {k: v for k, v in agents.items() if k != id}
            return self.setRouterSettings({'agents': {**agents, **({id: profile} if profile else {})}})

    def routerSettings(self, *, refresh_catalogue=False):
        from .model_router import request_profiles
        from .model_catalogue import cached_free_routes
        routes = cached_free_routes(refresh=refresh_catalogue)
        if agent_setting('localModels'):  # Settings › Agents › Run local models: Ollama / LM Studio join every model choice
            from urllib.request import urlopen as opener
            from .model_catalogue import local_models
            routes = {**routes, 'models': [*routes['models'], *(row['route'] for row in local_models(opener=opener, timeout=AGENT_PROBE['params']['local_models_seconds']))]}
        return {**read_router_settings(), **routes, 'requests': request_profiles()}

    def setRouterSettings(self, changes):
        if type(changes) is not dict:
            raise ValueError('Router settings must be an object.')
        from .canvas_documents import locked, write_json_atomic
        path = router_settings_path()
        with _ROUTER_LOCK, locked(path):  # agents change the router from their own processes too
            values = _checked_router_settings({**read_router_settings(), **changes})
            write_json_atomic(path, json.dumps(stamp_test_write(values), ensure_ascii=False, allow_nan=False))
        return values

    def _secrets(self, listing=None):
        from .model_router import list_social_credentials
        listing = list_social_credentials() if listing is None else listing
        return [{'id': row['vault_entry'], 'name': row.get('display_name') or row['account_id'],
                 'status': 'Connected', 'vault_entry': row['vault_entry'], 'provider': row['provider'],
                 'account_id': row['account_id'], 'disconnectable': row.get('disconnectable', True)}
                for row in [*listing['items'], *listing.get('stored_items', [])]]

    def disconnectSecret(self, id):
        from .model_router import revoke_social_credential
        matches = [row for row in self._secrets() if row['id'] == id]
        if type(id) is not str or len(matches) != 1 or not matches[0]['disconnectable']:
            raise ValueError('Choose an existing connected account, then retry.')
        row = matches[0]
        result = revoke_social_credential({key: row[key] for key in ('vault_entry', 'provider', 'account_id')})
        remaining = self._secrets()
        if result.get('ok') is not True or any(item['id'] == id for item in remaining):
            raise ValueError('Disconnect was not confirmed. Refresh connected accounts before retrying.')
        return {**result, 'secrets': remaining}

    def companionState(self):
        return {'mode': 'idle', 'x': None, 'y': None, 'pinned': False,
                **self._control_preferences().get('companion', {})}

    def setCompanionState(self, values):
        if (type(values) is not dict or not values or set(values) - {'mode', 'x', 'y', 'pinned'}
                or ('mode' in values and (type(values['mode']) is not str or
                    values['mode'] not in {'idle', 'listening', 'thinking', 'speaking', 'done'}))
                or ('pinned' in values and type(values['pinned']) is not bool)
                or (('x' in values) != ('y' in values))
                or any(type(values[key]) not in (int, float) or not math.isfinite(values[key])
                       or not -100000 <= values[key] <= 100000 for key in ('x', 'y') if key in values)):
            raise ValueError('Use a companion mode, a finite x/y position and an on/off pin.')
        self._save(self._subject(), {'companion': {**self.companionState(), **values}})
        return {'companion': self.companionState()}

    def readControls(self, refresh_models=False):
        from .model_router import ProviderCredentialError, list_social_credentials
        result = {'companion': self.companionState(),
                  'routerAgents': read_router_settings()['agents'],
                  'controlErrors': {}}
        try:
            listing = list_social_credentials()
            result['secrets'] = self._secrets(listing)
            if listing.get('issues'):
                result['controlErrors']['secrets'] = ' '.join(item['message'] for item in listing['issues'])
        except ProviderCredentialError:
            result['secrets'] = []
            result['controlErrors']['secrets'] = 'Connected account index could not be read. Refresh Connections.'
        try:
            result['providerModels'] = self._provider_models(refresh_models is True)
        except ValueError:
            result['providerModels'] = {}
            result['controlErrors']['providerModels'] = 'Model catalogue unavailable. Refresh Agents.'
        return result

    @staticmethod
    def exposeSettingsPage(page):
        from .canvas_documents import thing_items
        items = [row for row in thing_items() if (row.get('setting') or {}).get('page') == page]
        if not items:
            raise ValueError('This page has no editable Settings rows.')
        nodes = [{'id': 'setting:' + row['setting']['id'], 'item': row['id'], 'type': 'thing.setting',
                  'title': row['title'], 'params': {'setting': row['setting']['id']},
                  'position': {'x': 80 + i % 3 * 320, 'y': 100 + i // 3 * 240}}
                 for i, row in enumerate(items)]
        return {'id': nodes[0]['id'], 'page': page, 'nodes': nodes}

    def _roots(self):
        if self.workspace_roots is not None:
            return self.workspace_roots()
        from .nograph_server import JsonFile
        return JsonFile(state_directory() / 'settings/workspaces.json', {'roots': []}).read()['roots']

    def _workspace(self, id):
        if type(id) is not str or not id:
            raise ValueError('Choose a registered workspace in Account settings, then retry.')
        matches = [row for row in self._roots() if row.get('root_id', row.get('id')) == id]
        if len(matches) != 1:
            raise ValueError('This workspace is no longer registered. Refresh Account settings.')
        return matches[0]

    def _graph(self, id):
        from .session_files import SessionFiles
        if type(id) is not str or id != SessionFiles().canvas()['root']:
            raise ValueError('The session changed. Refresh Settings and retry.')

    @staticmethod
    def _roots_file():
        from .nograph_server import JsonFile
        return JsonFile(state_directory() / 'settings/workspaces.json', {'roots': []})

    def _policy(self, id, root=None):
        """The workspace's policy lives on its own row in settings/workspaces.json (key 'policy')."""
        self._migrate_policies(root)
        return dict(self._workspace(id).get('policy') or {})

    def _migrate_policies(self, root=None):
        """Policies saved in account.json before the one-owner move go onto their workspace rows, once; nothing is
        lost: a policy whose workspace is not registered stays in the old key until that folder is registered again."""
        root = root or self._subject()
        legacy = self._preferences(root).get('workspacePolicies')
        if not legacy:
            return
        from .canvas_documents import locked
        store = self._roots_file()
        with store.lock, locked(store.path):  # the workspace list is written from other processes too
            held = store.read()
            ids ={row.get('root_id') for row in held.get('roots', [])}
            for row in held.get('roots', []):
                if row.get('root_id') in legacy:
                    row['policy'] = {**legacy[row['root_id']], **(row.get('policy') or {})}
            store.write(held)
        left = {id: policy for id, policy in legacy.items() if id not in ids}
        prefs = {key: value for key, value in self._preferences(root).items() if key != 'workspacePolicies'}
        self.store.write(root, {**prefs, **({'workspacePolicies': left} if left else {})})

    def setWorkspaceRules(self, id, values):
        workspace = self._workspace(id)
        if (type(values) is not dict or not values or set(values) - {'privacy', 'rules', 'shareLearning'}
                or ('privacy' in values and values['privacy'] not in ('Internal', 'Confidential', 'Secret'))
                or ('rules' in values and (type(values['rules']) is not str or len(values['rules']) > 16000))
                or ('shareLearning' in values and type(values['shareLearning']) is not bool)):
            raise ValueError('Use a private privacy tier, text rules and an on/off learning choice.')
        if workspace.get('privacy') == 'public':
            raise ValueError('Register this client folder as private before saving private workspace rules.')
        policy = {**self._policy(id), **values}
        if policy.get('privacy') == 'Secret' and policy.get('shareLearning'):
            raise ValueError('Secret work cannot share learned rules. Turn team learning off first.')
        from .canvas_documents import locked
        store = self._roots_file()
        with store.lock, locked(store.path):
            held = store.read()
            for row in held.get('roots', []):
                if row.get('root_id') == id:
                    row['policy'] = policy
            store.write(held)
        return {'workspace': id, 'policy': self._policy(id), 'message': 'Workspace policy saved'}

    def setGraphWorkspaces(self, graph, ids):
        self._graph(graph)
        if type(ids) is not list or len(ids) > 100 or any(type(id) is not str for id in ids) or len(set(ids)) != len(ids):
            raise ValueError('Choose each registered workspace at most once.')
        for id in ids:
            self._workspace(id)
        _me, root = self._account()
        held = self._preferences(root).get('graphWorkspaces', {})
        self._save(root, {'graphWorkspaces': {**held, graph: ids}})
        return {'workspaceIds': self._preferences(root)['graphWorkspaces'][graph], 'message': 'Graph workspaces saved'}

    def executionContext(self, graph):
        _me, root = self._account()
        prefs = self._preferences(root)
        return {'workspaces': [{'id': id, 'path': self._workspace(id).get('path', ''), **self._policy(id, root)}
                               for id in prefs.get('graphWorkspaces', {}).get(graph, [])], 'device': ''}

    def _devices(self):
        return []

    def selectDevice(self, id):
        selected = next((row for row in self._devices() if row['id'] == id and row['available']), None)
        if selected is None:
            raise ValueError('This device is unavailable. Open BABOOM on that device, refresh Access, then retry.')
        raise ValueError('This device is connected, but browser task routing has no receipt-bound device handoff. '
                          'Open its BABOOM device handoff node to send work; the current task target was kept.')

    def grantAccess(self, id):
        raise ValueError('Graph permission requests are unavailable. Use the current Approve card.')


    def _backups(self):
        return []

    def backUpNow(self):
        raise ValueError('Graph journal backups are unavailable. Canvas files retain their own history.')

    def rollBack(self, id):
        raise ValueError('Graph journal restore is unavailable. Open the session file and its History.')


    def read(self):
        me, root = self._account()
        prefs = self._preferences(root)
        companies = self.cloud('GET', '/v1/companies/mine').get('companies', [])
        active = next((x for x in companies if x.get('is_current')), None)
        detail = self.cloud('GET', '/v1/companies/' + quote(active['id'], safe='')) if active else {}
        if active:  # Office policy: this PC follows the office's lock (members) and shows it (everyone)
            try:
                apply_office_policy(self.cloud('GET', '/v1/companies/{company_id}/policy'.format(
                    company_id=quote(active['id'], safe=''))), active.get('role'), _settings_file())
            except ValueError as missing:
                from logging import getLogger
                getLogger(__name__).warning('office policy not read (%s); this PC keeps its values', missing)
        profile = {key: me[field] for key, field in (('name', 'full_name'), ('firm', 'firm_name'))
                   if isinstance(me.get(field), str) and me[field].strip()}
        # The account picture (Google sign-in) is read live from the account, never copied into a file here.
        if _account_picture(me.get('picture')):
            profile['picture'] = me['picture']
        billing = self._billing(me, prefs)
        errors = {}
        try:
            invitations = self.cloud('GET', '/v1/companies/invites/mine').get('invitations', [])
        except CloudRouteUnavailable as missing:
            # A cloud deploy behind the app is ours to fix, not the founder's: no invitations, logged, no toast.
            import logging
            logging.getLogger(__name__).warning('cloud lacks /v1/companies/invites/mine (%s); no office invitations shown', missing)
            invitations = []
        return {'profile': {**profile, **prefs.get('profile', {}), 'plan': plan_label(me['plan'])},
                'firms': companies, 'activeFirm': active['id'] if active else '',
                'people': [{'id': m['user_id'], 'name': m.get('full_name') or m['email'],
                            'email': m['email'], 'accessRole': {'owner': 'Owner', 'admin': 'Administrator',
                            'member': 'Member', 'viewer': 'Viewer'}[m['role']],
                            'expires': m.get('access_until') or ''} for m in detail.get('members', [])],
                'billing': billing, 'controlErrors': errors,
                'officeInvitations': invitations}

    def updateProfile(self, values):
        allowed = {'name', 'firm', 'role', 'presence', 'photo'}
        if type(values) is not dict or not values or set(values) - allowed:
            raise ValueError('Edit your name, firm, role, status or photo here; identity changes use browser sign-in.')
        for field in ('name', 'firm'):
            if field in values and (type(values[field]) is not str or not values[field].strip() or len(values[field].strip()) > 120):
                raise ValueError('Use a name and firm between 1 and 120 characters.')
        if 'role' in values and (type(values['role']) is not str or len(values['role'].strip()) > 160 or any(ord(c) < 32 for c in values['role'])):
            raise ValueError('Use a role of up to 160 characters.')
        if 'presence' in values and values['presence'] not in ('Available', 'Busy', 'Away'):
            raise ValueError('Choose Available, Busy or Away.')
        if 'photo' in values and (type(values['photo']) is not str or len(values['photo']) > 48000 or (
                values['photo'] != '' and not re.fullmatch(r'data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+', values['photo']))):
            raise ValueError('Use a cropped JPEG, PNG or WebP image.')
        _me, root = self._account()
        normalized = {k: v if k == 'photo' else v.strip() for k, v in values.items()}
        profile = {**self._preferences(root).get('profile', {}), **normalized}
        self._save(root, {'profile': profile})
        keys = set(values)
        message = ('Name saved.' if keys == {'name'}
                   else 'Role saved. Agents read it on the You node.' if keys == {'role'}
                   else ('Photo updated.' if normalized['photo'] else 'Photo removed.') if keys == {'photo'}
                   else 'Profile saved')
        return {'profile': profile, 'message': message}

    def _company(self):
        rows = self.cloud('GET', '/v1/companies/mine').get('companies', [])
        selected = next((r for r in rows if r.get('is_current')), None)
        if not selected:
            raise ValueError('Select your office in Account settings, then retry.')
        return quote(selected['id'], safe='')

    def selectFirm(self, id):
        if type(id) is not str or not id:
            raise ValueError('Choose an office from your account memberships.')
        result = self.cloud('POST', '/v1/companies/' + quote(id, safe='') + '/switch', {})
        return {**result, **self.read()}

    def invitePerson(self, email):
        if type(email) is not str or '@' not in email or len(email) > 254:
            raise ValueError('Enter your teammate’s email address and retry.')
        ends = declared_setting('Account.Access ends')
        access = {'access_days': {'30 days': 30, '90 days': 90}[ends]} if ends in ('30 days', '90 days') else {}
        if ends == 'When the project ends':
            access = {'access_until': active_project_end()}
            if not access['access_until']:
                raise ValueError('Access ends: set the project end date in Settings > Account first.')
        result = self.cloud('POST', '/v1/companies/' + self._company() + '/invites',
                            {'email': email.strip(), 'role': declared_setting('Account.Role for new invites').lower(), **access})
        # An issued invite is not proof that the mail provider delivered it.
        return {'email': result['email'], 'message': 'Invitation issued; delivery is confirmed by your mail provider.'}

    def acceptOfficeInvitation(self, id):
        if type(id) is not str or not id:
            raise ValueError('Refresh your office invitations and choose one belonging to this account.')
        self.cloud('POST', '/v1/companies/invites/accept', {'invite_token': id})
        return self.read()

    def declineOfficeInvitation(self, id):
        if type(id) is not str or not id:
            raise ValueError('Refresh your office invitations and choose one belonging to this account.')
        self.cloud('POST', '/v1/companies/invites/decline', {'invite_token': id})
        return self.read()

    def archiveActivity(self):
        if self.content is None or self.authentication_context is None:
            raise ValueError('Reopen ArchHub through its launcher to use the active conversation owner.')
        report = self.content.maintain_retention(authentication_context=self.authentication_context)
        return {'retention': report, 'message': '%s: %s conversations archived; %s protected.' % (report['status'], report['archived'], report['protected'])}

    def setTeamAccess(self, id, values):
        roles = {'Owner': 'owner', 'Administrator': 'admin', 'Member': 'member', 'Viewer': 'viewer'}
        if type(id) is not str or not id or type(values) is not dict or not values or set(values) - {'accessRole', 'expires'}:
            raise ValueError('Select an existing team member and edit role or access date.')
        if 'accessRole' in values and values['accessRole'] not in roles:
            raise ValueError('Choose Owner, Administrator, Member or Viewer.')
        company = self._company()
        if values.get('accessRole') == 'Owner':
            self.cloud('POST', '/v1/companies/' + company + '/transfer-ownership', {'new_owner_user_id': id})
        else:
            body = {('role' if k == 'accessRole' else 'access_until'): roles[v] if k == 'accessRole' else v for k, v in values.items()}
            self.cloud('PATCH', '/v1/companies/{company_id}/members/{user_id}'.format(company_id=company, user_id=quote(id, safe='')), body)
        return self.read()

    def _billing(self, me, prefs):
        plans = self.cloud('GET', '/v1/billing/plans')
        selected = prefs.get('billing', {})
        return {'status': me['plan'], 'requestedPlan': plan_label(selected.get('requestedPlan') or me['plan']),
                'planOptions': list(dict.fromkeys(PLAN_LABELS.values())),
                'cycle': selected.get('cycle', 'Monthly'), 'checkout': selected.get('checkout'),
                'invoices': plans.get('invoices', []), 'limitReached': me.get('remaining_messages') == 0,
                'plans': plans.get('tiers', []), 'offer': {'pricingVisible': plans.get('pricing_visible'), 'currency': plans.get('currency')},
                'remainingMessages': me.get('remaining_messages'), 'periodEnd': me.get('period_end')}

    def refreshBilling(self):
        me, root = self._account()
        return {'billing': self._billing(me, self._preferences(root)),
                'profile': {'plan': plan_label(me['plan'])}}

    def setBilling(self, values):
        if type(values) is not dict or not values or set(values) - {'requestedPlan', 'cycle', 'checkout'}:
            raise ValueError('Edit a billing plan or cycle, then review it.')
        me, root = self._account()
        billing = self._billing(me, self._preferences(root))
        if 'cycle' in values and values['cycle'] not in ('Monthly', 'Annual'):
            raise ValueError('Choose Monthly or Annual billing.')
        if 'checkout' in values and values['checkout'] is not None:
            raise ValueError('Create checkout with Review plan; payment confirmation belongs to billing.')
        if 'requestedPlan' in values:
            plans = billing['plans']
            ids = {x.get('tier') for x in plans} if isinstance(plans, list) else set(plans)
            if values['requestedPlan'] not in PLAN_LABELS.values() or _PLAN_TIERS[values['requestedPlan']] not in ids:
                raise ValueError('Refresh billing and choose a currently published plan.')
        saved = {**self._preferences(root).get('billing', {}), **values}
        self._save(root, {'billing': saved})
        return self.refreshBilling()

    def prepareCheckout(self):
        me, root = self._account()
        b = self._billing(me, self._preferences(root))
        result = self.cloud('POST', '/v1/billing/checkout', {'tier': _PLAN_TIERS.get(b['requestedPlan'], b['requestedPlan']), 'annual': b['cycle'] == 'Annual'})
        url = result.get('checkout_url') or result.get('url')
        if not url:
            raise ValueError('Billing did not return a checkout. Refresh billing and review the published offer.')
        self._save(root, {'billing': {**self._preferences(root).get('billing', {}), 'checkout': {'url': url, 'plan': b['requestedPlan'], 'cycle': b['cycle'], 'status': 'Awaiting payment provider confirmation'}}})
        return {**self.refreshBilling(), 'open_url': url}

    def completeCheckout(self):
        return self.refreshBilling()

    def retryPayment(self):
        result = self.cloud('GET', '/v1/billing/portal')
        return {'open_url': result.get('url') or result.get('portal_url'), **self.refreshBilling()}

    def downgradeBilling(self):
        # The billing portal owns cancellation and its confirmation; no local entitlement write.
        return self.retryPayment()

    def checkDependencies(self):
        return {'dependencies': self.dependencies.check()}

    ACCOUNT = ('read', 'updateProfile', 'invitePerson', 'selectFirm', 'setTeamAccess', 'setBilling', 'refreshBilling',
               'prepareCheckout', 'completeCheckout', 'retryPayment', 'downgradeBilling', 'acceptOfficeInvitation',
               'declineOfficeInvitation', 'manageDependency', 'ensureDependency', 'checkDependencies',
               'readWatchGrants', 'inviteWatcher', 'stopWatcher', 'readWatching', 'readWatchedSession',
               'setWorkspaceRules')

    # Invite to watch (watch_grants.py): one named account, one saved session, read-only, owner-revocable.
    def _watch(self):
        from .watch_grants import WatchGrants
        me, root = self._account()
        return WatchGrants(
            cloud=self.cloud, account=lambda: me, workspace=self._workspace,
            policy=lambda id: self._policy(id, root).get('privacy'),
            read_prefs=lambda: self._preferences(root), save_prefs=lambda values: self._save(root, values))

    def readWatchGrants(self):
        try:
            return self._watch().capability()
        except ValueError as refused:
            return {'capability': False, 'reason': str(refused), 'grants': []}

    def inviteWatcher(self, session_path, email, ends):
        return self._watch().invite(session_path, email, ends)

    def stopWatcher(self, grant_id):
        return self._watch().stop(grant_id)

    def readWatching(self):
        try:
            return self._watch().watching()
        except ValueError as refused:
            return {'capability': False, 'reason': str(refused), 'watching': []}

    def readWatchedSession(self, grant_id):
        return self._watch().view(grant_id)

    def manageDependency(self, id, action):
        return self.dependencies.manage(id, action)

    def ensureDependency(self, id):
        rows = self.dependencies.check()
        row = next((row for row in rows if row['id'] == id), None)
        if row is None:
            raise ValueError('Choose a listed dependency.')
        if row['state'] in ('Ready', 'Update ready'):
            return {'dependencies': rows}
        return self.manageDependency(id, 'Repair' if row['state'] == 'Needs repair' else 'Install')


def cloud_call(method, path, body=None, *, timeout_seconds=15, session=None):
    from .cloud_session import cloud_session_path, _pinned_base
    from .cloud_signin import read_cloud_session
    from urllib.request import Request, urlopen  # here: a hook reads settings and never calls the cloud
    try:
        held = session if session is not None else read_cloud_session(cloud_session_path())
    except (OSError, ValueError):
        raise ValueError('Not signed in. Sign in with your browser, then retry.') from None
    if not held.get('token'):
        raise ValueError('Not signed in. Sign in with your browser, then retry.')
    request = Request(_pinned_base(held) + path, method=method,
                      data=None if body is None else json.dumps(body).encode('utf-8'),
                      headers={'Authorization': 'Bearer ' + held['token'], 'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            result = json.loads(response.read(1024 * 1024))
    except HTTPError as error:
        if error.code == 410 and method == 'GET' and path.startswith('/v1/watching/'):
            from .watch_grants import WatchEnded
            raise WatchEnded('This shared session cannot be shown now.') from None
        if error.code == 404 and ((method == 'GET' and path in ('/v1/companies/invites/mine', '/v1/devices'))
                                  or path.startswith(('/v1/watch-grants', '/v1/watching'))):
            raise CloudRouteUnavailable('Cloud feature unavailable. Update the cloud service and retry.') from None
        raise ValueError('Cloud backend refused (HTTP %s). Refresh account status and retry.' % error.code) from None
    except OSError:
        raise ValueError('Cloud backend unreachable. Check your connection and retry.') from None
    except ValueError:
        raise ValueError('Cloud backend returned an invalid response. Refresh account status and retry.') from None
    if not isinstance(result, dict) or result.get('ok') is False:
        raise ValueError('Cloud backend returned an unconfirmed response. Refresh account status before retrying.')
    return result


def notification_reads(identity=None, settings=None):
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    settings = settings or JsonFile(profile_directory() / 'settings/settings.json', {})
    held = settings.read().get('notificationReads', [])
    if identity is not None:
        items = list(identity) if type(identity) in (list, tuple) else [identity]
        if any(type(item) is not str or not re.fullmatch(r'[a-z]+:[A-Za-z0-9_-]{1,160}', item) for item in items):
            raise ValueError('Choose a current notification.')
        if items:
            seen = set(items)
            deduped = list(dict.fromkeys(items))
            held = [key for key in held if key not in seen] + deduped
            settings.update({'notificationReads': held[-500:]})
    return set(held)


def canvas_tabs(function='readCanvasTabs', args=(), settings=None):
    """Open documents are local view metadata in the existing settings file."""
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    settings = settings or JsonFile(profile_directory() / 'settings/settings.json', {})
    if function == 'setCanvasTabs':
        value = args[0] if len(args) == 1 else None
        # expanded: the profile, thread and agent nodes show as their own cards; folded into the Session card by default. A view.
        if type(value) is not dict or set(value) - {'expanded', 'rail'} != {'tabs', 'active', 'split', 'collapsed'}:
            raise ValueError('Choose open task tabs and their view state.')
        tabs = value['tabs']
        if type(tabs) is not list or len(tabs) > 100:
            raise ValueError('Open at most 100 task tabs.')
        identities = set()
        for tab in tabs:
            # flow: this tab shows the Flow view (one socket in and out per node); a view, no session file changes.
            # title: the task title when the tab was opened, so a tab names its work even after the task is removed.
            if (type(tab) is not dict or set(tab) - {'flow', 'pinned', 'title'} != {'id', 'kept'} or
                    type(tab.get('title', '')) is not str or len(tab.get('title', '')) > 300 or
                    any(ord(c) < 32 for c in tab.get('title', '')) or
                    type(tab['id']) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', tab['id']) or
                    type(tab['kept']) is not bool or type(tab.get('flow', False)) is not bool or
                    type(tab.get('pinned', False)) is not bool or tab['id'] in identities):
                raise ValueError('Each open task tab needs a unique task identity.')
            identities.add(tab['id'])
        if 'rail' in value:
            rail = value['rail']
            if (type(rail) is not list or len(rail) > 50 or len(set(rail)) != len(rail) or
                    any(type(item) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', item) for item in rail)):
                raise ValueError('Each pinned rail task needs a unique task identity.')
        if (type(value['collapsed']) is not bool or type(value.get('expanded', False)) is not bool or
                any(type(value[key]) is not str or value[key] and value[key] not in identities for key in ('active', 'split')) or
                value['split'] and value['split'] == value['active']):
            raise ValueError('Select different open task tabs for split view.')
        settings.update({'canvasTabs': value})
    return {'canvasTabs': settings.read().get('canvasTabs', {'tabs': [], 'active': '', 'split': '', 'collapsed': False})}


HOME_BLOCKS = ('sessions', 'projects', 'brain', 'community', 'news', 'account')


def _validate_home_board(board):
    """Home's board of blocks: each a type, a size on the 4-column grid and its own parameters (text, or a set of words)."""
    def word(item, most=120):
        return type(item) is str and len(item) <= most and not any(ord(c) < 32 for c in item)
    blocks = board.get('blocks') if type(board) is dict else None
    if (type(board) is not dict or set(board) != {'v', 'blocks'} or board['v'] != 3 or type(blocks) is not list or len(blocks) > 24
            or len({b.get('id') for b in blocks if type(b) is dict}) != len(blocks)):
        raise ValueError('Choose the blocks on Home.')
    for b in blocks:
        if (type(b) is not dict or set(b) != {'id', 'type', 'w', 'h', 'p'} or type(b['id']) is not str
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', b['id']) or b['type'] not in HOME_BLOCKS
                or any(type(b[k]) is not int or not 1 <= b[k] <= 4 for k in ('w', 'h')) or type(b['p']) is not dict or len(b['p']) > 16
                or any(not word(k, 20) or not (word(v) or type(v) is list and len(v) <= 8 and all(word(x, 40) for x in v))
                       for k, v in b['p'].items())):
            raise ValueError('Choose a Home block: its type, a size from 1 to 4 and its parameters.')


def home_layout(function='readHomeLayout', args=(), settings=None):
    """Home view metadata stays with the existing Settings owner."""
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    settings = settings or JsonFile(profile_directory() / 'settings/settings.json', {})
    default = {'width': 300, 'collapsed': False, 'resume': '', 'order': [], 'hidden': []}
    if function == 'setHomeLayout':
        value = args[0] if len(args) == 1 else None
        allowed = set(default) | {'sections', 'board'}
        if type(value) is not dict or set(value) - allowed:
            raise ValueError('Your Home layout could not be saved.')
        # Settings can publish an empty or older record before Home finishes reading.
        # A board edit preserves session preferences and fills missing defaults.
        held = settings.read().get('homeLayout') or {}
        value = {**default, **{key: item for key, item in held.items() if key in allowed}, **value}
        if type(value['width']) is not int or not 240 <= value['width'] <= 440 or type(value['collapsed']) is not bool:
            raise ValueError('Choose a session list width from 240 to 440 pixels.')
        def valid_id(item):
            return type(item) is str and bool(re.fullmatch(r'[A-Za-z0-9_-]{1,128}', item))
        if type(value['resume']) is not str or value['resume'] and not valid_id(value['resume']):
            raise ValueError('Choose a session to resume.')
        for key in ('order', 'hidden'):
            rows = value[key]
            if type(rows) is not list or len(rows) > 1000 or any(not valid_id(item) for item in rows) or len(set(rows)) != len(rows):
                raise ValueError('Choose unique sessions for the Home list.')
        if 'sections' in value and (type(value['sections']) is not list or any(item not in ('Needs you', 'Working now', 'Today', 'Earlier this week', 'Older / archived') for item in value['sections'])):
            raise ValueError('Choose Home sections to collapse.')
        if 'board' in value:
            _validate_home_board(value['board'])
        settings.update({'homeLayout': value})
    held = settings.read().get('homeLayout', {})
    return {'homeLayout': {**{key: held.get(key, value) for key, value in default.items()},
                           **{key: held[key] for key in ('sections', 'board') if key in held}}}


DOCK_PANELS = ('workshop', 'library', 'map', 'insp', 'people', 'thread')
DOCK_PRESETS = ('Build', 'Review', 'Meeting')
DOCK_LAYOUT_KEYS = frozenset({'left', 'right', 'cmd', 'bottom', 'float', 'focus', 'closed', 'preset', 'savedName', 'savedChanged'})


def _one_dock_layout(held):
    """The user's one dock layout. A record from when each session kept its own gives the one he arranged last (the last entry)."""
    if 'layout' in held or not held.get('sessions'):
        return held.get('layout')
    return list(held['sessions'].values())[-1]


def _validate_dock_layout(layout):
    if type(layout) is not dict or not ({'left', 'right'} <= set(layout) <= DOCK_LAYOUT_KEYS):
        raise ValueError('Choose a left and a right dock.')
    layout = dict(layout)
    if 'cmd' in layout:
        if layout['cmd'] is None:
            layout.pop('cmd')
        else:
            cmd = layout['cmd']
            if (type(cmd) is not dict or set(cmd) != {'x', 'y'}
                    or not all(type(cmd[k]) in (int, float) and not isinstance(cmd[k], bool) and 0 <= cmd[k] <= 1 for k in ('x', 'y'))):
                raise ValueError('Choose a composer position from 0 to 1.')
    if 'focus' in layout:
        if layout['focus'] is None:
            layout.pop('focus')
        elif type(layout['focus']) is not bool:
            raise ValueError('Choose whether focus mode is active.')
    if 'preset' in layout:
        if layout['preset'] is None:
            layout.pop('preset')
        elif type(layout['preset']) is not str or layout['preset'] not in DOCK_PRESETS:
            raise ValueError('Choose a known dock preset.')
    if 'savedName' in layout:
        if layout['savedName'] in (None, ''):
            layout.pop('savedName')
            layout.pop('savedChanged', None)
        elif type(layout['savedName']) is not str or not 1 <= len(layout['savedName'].strip()) <= 80:
            raise ValueError('Choose a dock layout name from 1 to 80 characters.')
        else:
            layout['savedName'] = layout['savedName'].strip()
    if 'savedChanged' in layout:
        if layout['savedChanged'] is None:
            layout.pop('savedChanged')
        elif type(layout['savedChanged']) is not bool:
            raise ValueError('Choose whether the saved dock layout changed.')
    placed = []
    sides = [('left', {'w', 'c', 'st'}), ('right', {'c', 'st'})]
    if 'bottom' in layout:
        if layout['bottom'] is None:
            layout.pop('bottom')
        else:
            sides.append(('bottom', {'h', 'c', 'st'}))
    for side, keys in sides:
        dock = layout[side]
        if (type(dock) is not dict or set(dock) != keys or type(dock['c']) is not bool
                or type(dock['st']) is not list or len(dock['st']) > len(DOCK_PANELS)):
            raise ValueError('Choose the panels of the %s dock.' % side)
        if side == 'left' and (type(dock['w']) is not int or not 200 <= dock['w'] <= 520):
            raise ValueError('Choose a left dock width from 200 to 520 pixels.')
        if side == 'bottom' and (type(dock['h']) not in (int, float) or isinstance(dock['h'], bool) or not 80 <= dock['h'] <= 640):
            raise ValueError('Choose a bottom dock height from 80 to 640 pixels.')
        for slot in dock['st']:
            if (type(slot) is not dict or set(slot) != {'p', 'a', 'h', 'c'} or type(slot['c']) is not bool
                    or type(slot['p']) is not list or slot['a'] not in slot['p']
                    or type(slot['h']) not in (int, float) or isinstance(slot['h'], bool) or not 0.05 <= slot['h'] <= 20):
                raise ValueError('Choose the tabs, the open tab and the height of each stacked panel.')
            placed += slot['p']
    if 'float' in layout:
        if layout['float'] is None:
            layout.pop('float')
        else:
            floating = layout['float']
            if type(floating) is not list or len(floating) > len(DOCK_PANELS):
                raise ValueError('Choose floating dock panels.')
            for item in floating:
                if (type(item) is not dict or set(item) != {'id', 'x', 'y', 'w', 'h'}
                        or item['id'] not in DOCK_PANELS
                        or not all(type(item[k]) in (int, float) and not isinstance(item[k], bool) for k in ('x', 'y', 'w', 'h'))
                        or item['w'] < 120 or item['h'] < 80):
                    raise ValueError('Each floating panel needs an id, position and size.')
                placed.append(item['id'])
    if any(panel not in DOCK_PANELS for panel in placed) or len(set(placed)) != len(placed):
        raise ValueError('Each dock panel can sit in one place only.')
    if 'closed' in layout:
        if layout['closed'] is None or layout['closed'] == []:
            layout.pop('closed')
        else:
            closed = layout['closed']
            if (type(closed) is not list or len(closed) > len(DOCK_PANELS)
                    or any(panel not in DOCK_PANELS for panel in closed)
                    or len(set(closed)) != len(closed) or not set(closed).isdisjoint(placed)):
                raise ValueError('Each dock panel can sit in one place only.')
    return layout


def _saved_dock_layouts(held):
    saved = held.get('saved') if isinstance(held, dict) else None
    if not isinstance(saved, dict):
        return {}
    clean = {}
    for name, value in saved.items():
        if isinstance(name, str) and 1 <= len(name.strip()) <= 80 and isinstance(value, dict):
            try:
                clean[name.strip()] = _validate_dock_layout(value)
            except ValueError:
                continue
    return clean


def dock_layout(function='readDockLayout', args=(), settings=None):
    """Canvas dock layout: ONE record for the user, in the Settings owner file. Every session opens with it;
    switching session, going Home and back, or a restart leave it as he set it.

    The right dock's width is the existing 'Appearance.Inspector width' parameter, so it is not stored here."""
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    settings = settings or JsonFile(profile_directory() / 'settings/settings.json', {})
    if function == 'setDockLayout':
        if len(args) not in (1, 2):
            raise ValueError('Choose one dock layout.')
        layout = args[0]
        if layout is not None:  # None is Reset: back to the default layout
            layout = _validate_dock_layout(layout)
        with settings.lock:
            existing = settings.read().get('dockLayout', {})
            saved = _saved_dock_layouts(existing)
            if len(args) == 2:
                raw_saved = args[1]
                if raw_saved is None:
                    saved = {}
                elif type(raw_saved) is not dict or len(raw_saved) > 32:
                    raise ValueError('Choose up to 32 named dock layouts.')
                else:
                    saved = {}
                    for name, item in raw_saved.items():
                        if type(name) is not str or not 1 <= len(name.strip()) <= 80 or item is None:
                            raise ValueError('Choose a dock layout name and layout.')
                        saved[name.strip()] = _validate_dock_layout(item)
            elif isinstance(layout, dict) and layout.get('savedName') and not layout.get('savedChanged'):
                if layout['savedName'] not in saved and len(saved) >= 32:
                    raise ValueError('Choose up to 32 named dock layouts.')
                saved = {**saved, layout['savedName']: dict(layout)}
            record = {'layout': layout, **({'saved': saved} if saved else {})}
            settings.update({'dockLayout': record})  # the one record replaces any per-session records
            return {'dockLayout': record}
    held = settings.read().get('dockLayout', {})
    saved = _saved_dock_layouts(held)
    return {'dockLayout': {'layout': _one_dock_layout(held), **({'saved': saved} if saved else {})}}


def appearance_settings(function='readControls', args=(), settings=None):
    """Appearance rows and node bindings use the same validated settings owner."""
    from .nograph_server import JsonFile, Refused
    from .session_files import profile_directory
    settings = settings or JsonFile(profile_directory() / 'settings/settings.json', {})
    import re
    tokens = json.loads((Path(__file__).with_name('studio') / 'design-tokens.json').read_text(encoding='utf-8'))
    design, source = tokens['studio-scales'], tokens['archhub-directions']  # D-021: the design source's set
    dimensions = {
        'appearanceInspectorWidth': {'min': 240, 'max': 560, 'tokenId': 'layout.inspectorWidth'},
        'appearanceRowSpacing': {'min': 0, 'max': 16, 'tokenId': 'layout.nodeRowGap'},
        'appearanceNodeRadius': {'min': 0, 'max': 24, 'tokenId': 'node.radius'},
        'appearanceNodeHeader': {'tokenId': 'color.bgPanel'},
        'appearanceUiScale': {'min': 80, 'max': 140, 'step': 10},
        'appearanceWireWidth': {'min': 1, 'max': 6},
    }
    appearance = {
        'Appearance.Theme': ('appearanceTheme', 'Theme', 'Dark', ('Dark', 'Light', 'System')),
        'Appearance.High contrast': ('appearanceContrast', 'High contrast', False, ()),
        'Appearance.Canvas grid': ('appearanceGrid', 'Canvas grid', True, ()),
        'Appearance.Reduce motion': ('appearanceReduceMotion', 'Reduce motion', False, ()),
        'Appearance.Accent colour': ('appearanceAccent', 'Accent colour', '#d97757', ()),
        'Appearance.Text scale': ('appearanceTextScale', 'Text scale', 100, ()),
        'Appearance.Default zoom': ('appearanceDefaultZoom', 'Default zoom', 100, ()),
        'Appearance.Inspector width': ('appearanceInspectorWidth', 'Inspector width', int(design['layout']['inspectorWidth']['$value'].removesuffix('px')), ()),
        'Appearance.Row spacing': ('appearanceRowSpacing', 'Row spacing', int(design['layout']['nodeRowGap']['$value'].removesuffix('px')), ()),
        'Appearance.Node radius': ('appearanceNodeRadius', 'Node radius', int(source['node']['radius']['$value'].removesuffix('px')), ()),
        'Appearance.Node header colour': ('appearanceNodeHeader', 'Node header colour', source['color']['bgPanel']['$value'], ()),
        # Settings › This PC look rows (archhub-directions ROWS); app.jsx applies them, the canvas reads snap/wires.
        'Appearance.Theme set': ('appearanceThemeSet', 'Theme set', 'Forge', ('Forge', 'Blueprint', 'Vellum')),
        'Appearance.Panel colour': ('appearancePanelColour', 'Panel colour', THEME['bg_panel'], ()),
        'Appearance.Canvas colour': ('appearanceCanvasColour', 'Canvas colour', THEME['bg_canvas'], ()),
        'Appearance.Text colour': ('appearanceTextColour', 'Text colour', THEME['ink'], ()),
        'Appearance.UI scale': ('appearanceUiScale', 'UI scale', 100, ()),
        'Appearance.Density': ('appearanceDensity', 'Density', 'Comfortable', ('Comfortable', 'Compact')),
        'Appearance.Snap to grid': ('appearanceSnapGrid', 'Snap to grid', False, ()),
        'Appearance.Wires': ('appearanceWires', 'Wires', 'Always', ('Always', 'On hover', 'Hidden')),
        'Appearance.Wire width': ('appearanceWireWidth', 'Wire width', 2, ()),
        'Appearance.Event socket colour': ('appearanceEventColour', 'Event socket colour', THEME['cyan'], ()),
        'Appearance.Number socket colour': ('appearanceNumberColour', 'Number socket colour', THEME['warn'], ()),
        'Appearance.File socket colour': ('appearanceFileColour', 'File socket colour', THEME['ok'], ()),
        'Appearance.Yes / no socket colour': ('appearanceBooleanColour', 'Yes / no socket colour', THEME['purple'], ()),
    }
    preferences = settings.read()
    if function == 'setAppearance':
        if len(args) != 2 or not isinstance(args[0], str) or args[0] not in appearance:
            raise Refused('Choose a supported Appearance setting.')
        key, _label, default, choices = appearance[args[0]]
        value = args[1]
        if (choices and value not in choices) or (type(default) is bool and type(value) is not bool):
            raise Refused('Choose a valid value for this Appearance setting.')
        if isinstance(default, str) and default.startswith('#') and (not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value)):
            raise Refused('Choose a six-digit accent colour.')
        if key == 'appearanceTextScale' and (type(value) is not int or not 75 <= value <= 150):
            raise Refused('Choose a text scale from 75 to 150 percent.')
        if key == 'appearanceDefaultZoom' and (type(value) is not int or not 10 <= value <= 400):
            raise Refused('Choose a default zoom from 10 to 400 percent.')
        limits = dimensions.get(key, {})
        if 'min' in limits and (type(value) is not int or not limits['min'] <= value <= limits['max']):
            raise Refused('Choose a value within the Appearance setting limits.')
        with settings.lock:
            patch, remove = {key: value}, ()
            layout = settings.read().get('homeLayout', {})
            if key == 'appearanceInspectorWidth' and 'inner' in layout:
                layout = {name: item for name, item in layout.items() if name != 'inner'}
                if layout:
                    patch['homeLayout'] = layout
                else:
                    remove = ('homeLayout',)
            preferences = settings.update(patch, remove=remove)
    rows = [{'id': id, 'page': 'Appearance', 'label': label, 'default': default,
             'type': 'enum' if choices else 'boolean' if type(default) is bool else 'number' if type(default) is int else 'color',
             'value': preferences.get(key, default), 'overridden': key in preferences, 'storageKey': key,
             **dimensions.get(key, {}),
             **({'min': 75, 'max': 150} if key == 'appearanceTextScale' else {}),
             **({'min': 10, 'max': 400} if key == 'appearanceDefaultZoom' else {}),
             **({'options': list(choices)} if choices else {})}
            for id, (key, label, default, choices) in appearance.items()]
    return {'appearanceSettings': rows, 'homeLayout': preferences.get('homeLayout', {})}


def project_subfolder(value):
    """A portable project preference names only a subfolder; the workspace owns its root."""
    from pathlib import PurePosixPath, PureWindowsPath
    if type(value) is not str or len(value) > 4096 or any(c in value for c in ('\x00', '\r', '\n', ':')):
        raise ValueError('Use a relative project subfolder, or leave it empty for the project root.')
    relative = PurePosixPath(value.replace('\\', '/'))
    if any(part.endswith((' ', '.')) or any(ord(c) < 32 or c in '<>\"|?*' for c in part) or re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', part) for part in relative.parts):
        raise ValueError('Use ordinary project subfolder names without reserved characters or trailing dots/spaces.')
    if PureWindowsPath(value).drive or relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Use a relative project subfolder without parent traversal or an absolute path.')
    return value


# Settings › Agents: one plain owner (settings.json) for each row; the code that does the work reads it with
# agent_setting(). (design id, label, card, default, choices or (min, max)); every row is also a Setting node.
from .hook_decision import DEFAULT_RUN_MODE, RUN_MODES, RUN_MODE_LOCK_KEY, RUN_MODE_ROW


AGENT_SETTINGS = (
    ('runMode', 'Run mode', 'What agents may do', DEFAULT_RUN_MODE, RUN_MODES),
    ('effort', 'Effort', 'Models', 'Medium', ('Low', 'Medium', 'High')),
    ('switchOnLimit', 'Switch when a model hits its limit', 'Models', True, ()),
    ('localModels', 'Run local models', 'Models', False, ()),
    ('finishReport', 'Agents finish and report', 'What agents may do', True, ()),
    ('runSecs', 'Time per run', 'What agents may do', 600, (10, 600)),
    ('elemLimit', 'Elements one write may change', 'What agents may do', 150, (10, 1000)),
    ('runCalls', 'Model calls per run', 'What agents may do', 20, (1, 20)),
    ('maxRuns', 'Running agents at once', 'What agents may do', 6, (1, 6)),
    ('loopCap', 'Loop rounds', 'What agents may do', 1000, (10, 1000)),
    ('dailyTokens', 'Daily tokens per agent', 'What agents may do', 'No cap', ('No cap', '50k tokens', '200k tokens', '1M tokens')),
    ('budgetWindow', 'Token budget counts over', 'What agents may do', '24 hours', ('24 hours', '7 days', '30 days')),
    ('driftCheck', 'Watch agent checks for outside changes', 'What agents may do', True, ()),
    ('questionsDay', 'Questions an agent may ask you a day', 'What agents may do', 50, (0, 50)),
    ('wsWho', 'Who may message whom', 'Workshop', 'Anyone', ('Anyone', 'Coordinator', 'Only you')),
    ('autoTo', 'Automation messages go to', 'Workshop', 'You', ('You', 'Coordinator', 'BABOOM')),
    ('trigConcurrency', 'If it is still running', 'Automations', 'Skip', ('Skip', 'Queue')),
    ('trigCatchUp', 'Runs missed while closed', 'Automations', 'Skip', ('Skip', 'Run once')),
    ('meetJoin', 'Joins meetings', 'Meetings', 'Ask me each time', ('Ask me each time', 'Meetings I organise', 'All my Teams meetings')),
    ('meetName', 'Name in the meeting', 'Meetings', 'BABOOM', ''),
    ('meetLang', 'Meeting language', 'Meetings', 'Arabic and English', ('Arabic and English', 'English', 'Arabic')),
    ('meetAnswer', 'Meeting agent speaks', 'Meetings', 'Only when asked', ('Only when asked', 'When it knows the answer')),
    ('meetSilence', 'Waits for a pause of', 'Meetings', 800, (400, 2000)),
    ('bbStart', 'Start with ArchHub', 'BABOOM', True, ()),
    ('bbShowsAs', 'Shows as', 'BABOOM', 'Screen', ('Screen', 'Tray', 'Hidden')),
    ('bbPresence', 'Presence', 'BABOOM', 'Normal', ('Hidden', 'Quiet', 'Normal', 'Lively')),
    ('bbDnd', 'Do not disturb', 'BABOOM', 'Off', ('Off', 'In meetings', 'While I work in Revit or CAD', 'Always')),
    ('bbPersona', 'Persona', 'BABOOM', '', ''),
    ('bbSpeech', 'Speaks at most', 'BABOOM', 6, (0, 6)),
    ('bbVoice', 'Voice', 'BABOOM', True, ()),
    ('moments', 'Reactions', 'BABOOM', True, ()),
    ('bbThrottle', 'Quiet between reactions', 'BABOOM', 10, (0, 60)),
    # The web reader (agent_parity_tools.web_fetch outline mode) reads these live; the skip list is comma separated.
    ('outline_tokens', 'Web reader outline length', 'Web reader', 500, (100, 20000)),
    ('outline_browser_fallback', 'Read blocked pages with the browser', 'Web reader', True, ()),
    ('outline_fallback_skip', 'Sites never read with the browser', 'Web reader', '', ''),
)


# Declared parameter: how long Settings waits for Ollama / LM Studio to list local models.
AGENT_PROBE = {'id': 'settings.agents.probe', 'params': {'local_models_seconds': 1.0}}


def agent_setting(key, settings=None, environment=None):
    """The saved Settings › Agents value (or its default) for the code that does that work."""
    spec = next(row for row in AGENT_SETTINGS if row[0] == key)
    if settings is None:
        try:  # state_directory() is profile_directory(); kept import-light for the agent hooks that read it
            held = json.loads((state_directory(environment) / 'settings' / 'settings.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            held = {}
    else:
        held = settings.read()
    if key == 'runMode' and (not isinstance(held, dict) or 'agents.runMode' not in held):
        from .hook_decision import everywhere_run_mode
        return everywhere_run_mode(state_directory(environment) / 'settings')[0]
    value = held.get('agents.' + key, spec[3]) if type(held) is dict else spec[3]
    return value if type(value) is type(spec[3]) else spec[3]


def display_name(environment=None):
    """Settings › Account › Display name: how the app and agents name the user, read live; 'You' when unset."""
    try:
        held = json.loads((state_directory(environment) / 'settings' / 'settings.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        held = {}
    name = held.get('profileName') if type(held) is dict else None
    return name.strip() or 'You' if type(name) is str else 'You'


def user_handles(environment=None):
    """Every Workshop address that means the user: the fixed keys plus the current display name, casefolded."""
    return {'founder', 'you', 'owner', display_name(environment).casefold()}


def _agent_rows(function, args, settings):
    rows = []
    for key, label, card, default, limits in AGENT_SETTINGS:
        identity, storage = 'Agents.' + label, 'agents.' + key
        if args and args[0] == identity and function in ('setAppearance', 'resetAppearance'):
            if function == 'resetAppearance':
                settings.update({}, remove=[storage])
            else:
                value = args[1]
                if (type(value) is not type(default) or type(default) is str and (
                        (limits and value not in limits) or
                        (not limits and (len(value) > 400 or any(ord(c) < 32 for c in value)))) or
                        type(default) is int and not limits[0] <= value <= limits[1]):
                    raise ValueError('Choose a valid value for ' + label + '.')
                settings.update({storage: value})
            function, args = 'readControls', ()
        row = {'id': identity, 'storageKey': storage, 'page': 'Agents', 'group': card, 'label': label, 'default': default,
               'type': 'boolean' if type(default) is bool else 'number' if type(default) is int else 'choice' if limits else 'text',
               'value': agent_setting(key, settings)}
        if type(default) is int:
            row.update(control='range', min=limits[0], max=limits[1])
        elif limits:
            row['options'] = list(limits)
        rows.append(row)
    return function, args, rows


# Settings card text (help, design control) for each owner row: the one definition every surface reads.
ROW_TEXT = {
    "Projects.Stage": {"help":"Agents pick checks and deliverables for this stage"},
    "Projects.Length": {"help":"Dimensions, schedules and agent answers"},
    "Projects.Area": {"help":"Room areas and schedules","presentation":"seg"},
    "Projects.Length precision": {"help":"Decimal places shown","presentation":"step","unit":"decimals"},
    "Projects.Area precision": {"help":"Decimal places shown","presentation":"step","unit":"decimals"},
    "Projects.Angle precision": {"help":"Decimal places shown","presentation":"step","unit":"decimals"},
    "Projects.Dates": {"help":"Title blocks, registers and file names"},
    "Projects.Office standard folder": {"help":"Where agents read the office standard"},
    "Projects.Standard website": {"help":"Links in agent answers open here"},
    "Projects.Parameter names": {"help":"The dictionary agents use for parameters"},
    "Projects.Knows the Office standard": {"help":"His answers cite the standard rule they follow"},
    "Projects.Revit template": {"help":"New models and native details start from it"},
    "Projects.AutoCAD template": {"help":"New drawings start from it"},
    "Projects.Title block": {"help":"Used when agents create sheets"},
    "Projects.Sheet size": {"help":"Default for new sheets and PDF sets","presentation":"seg"},
    "Projects.Drawing labels": {"help":"Language of tags, titles and notes on drawings"},
    "Projects.Model detail": {"help":"Default level of development from the BEP"},
    "Projects.Coordinates": {"help":"How new models are placed"},
    "Projects.Survey point east": {"help":"Metres, in the project coordinate system"},
    "Projects.Survey point north": {"help":"Metres, in the project coordinate system"},
    "Projects.Survey point elevation": {"help":"Metres above datum"},
    "Projects.Angle to true north": {"help":"From project north, clockwise"},
    "Projects.Central model folder": {"help":"Where the central model lives"},
    "Projects.Sync with central every": {"help":"Agents sync on this beat while they work in the model"},
    "Projects.Give back borrowed elements on sync": {"help":"Others can edit them straight away"},
    "Projects.IFC version": {"help":"For exports and checks"},
    "Projects.IFC export setup": {"help":"Property sets and mappings"},
    "Projects.BCF version": {"help":"Issues read and written in this version"},
    "Projects.Pen table": {"help":"Colour to lineweight when printing"},
    "Projects.Sheet set": {"help":"What Publish PDF prints by default"},
    "Projects.Default scale": {"help":"For new views and prints"},
    "Projects.Layer standard": {"help":"Layer names agents use in DWG"},
    "Projects.Colour to lineweight": {"help":"How colours print"},
    "Projects.DWG export setup": {"help":"Revit to DWG mapping"},
    "Projects.DWG version": {"help":"For exports"},
    "Projects.Name pattern": {"help":"Every file agents save follows it"},
    "Projects.Originator code": {"help":"Your office code in file names"},
    "Projects.Revisions": {"help":"How revisions are numbered"},
    "Projects.Check names before saving": {"help":"A wrong name is fixed before the file is written"},
    "Projects.Projects folder": {"help":"Where project folders live"},
    "Projects.Folder order": {"help":"How the CDE tree nests"},
    "Projects.Discipline codes": {"help":"Codes used in folders and file names"},
    "Agents.Effort": {"help":"How hard models think before answering","presentation":"seg"},
    "Agents.Switch when a model hits its limit": {"help":"Moves to the next model in the fallback order instead of waiting"},
    "Agents.Run local models": {"help":"Ollama on this PC or the office server. On adds local models to every model choice"},
    "Agents.Run mode": {"help":"Ask me: every write waits for Approve. Run, ask for risky: sends, publishes and deletes still wait. Run without asking: only money, a deploy and deleting your files still wait. Approved up front: you agreed ahead; only money, deploys, public sends and writes into Revit, AutoCAD or 3ds Max wait. Plan only: agents plan, nothing changes","presentation":"seg"},
    "Agents.Agents finish and report": {"help":"They close the task and post the result instead of stopping halfway"},
    "Agents.Time per run": {"help":"A workflow run stops and asks after this"},
    "Agents.Model calls per run": {"help":"Above it the run asks before calling again"},
    "Agents.Elements one write may change": {"help":"A bigger change waits for your Approve"},
    "Agents.Daily tokens per agent": {"help":"Counted over 24 hours; above it the agent asks you first"},
    "Agents.Token budget counts over": {"help":"The window the daily tokens and per-agent caps use"},
    "Agents.Questions an agent may ask you a day": {"help":"Above it the agent decides by your rules and reports"},
    "Agents.Running agents at once": {"help":"Above this, a new run waits in line instead of slowing the PC","presentation":"step"},
    "Agents.Loop rounds": {"help":"A loop stops here even if its list is not done"},
    "Agents.Watch agent checks for outside changes": {"help":"Each agent runs a check before and after it works. If someone changes one outside ArchHub, it shows below"},
    "Agents.Who may message whom": {"help":"Agents message each other directly, only through the coordinator, or only you start a thread","presentation":"seg"},
    "Agents.Automation messages go to": {"help":"Who a scheduled or watching run reports to"},
    "Agents.If it is still running": {"help":"A new start is skipped, or waits its turn","presentation":"seg"},
    "Agents.Runs missed while closed": {"help":"Skip them, or run once when ArchHub opens","presentation":"seg"},
    "Agents.Joins meetings": {"help":"Teams meetings he may join for you"},
    "Agents.Name in the meeting": {"help":"What other people see"},
    "Agents.Meeting language": {"help":"Minutes go to Notion in this language"},
    "Agents.Meeting agent speaks": {"help":"In meetings it joins for you"},
    "Agents.Waits for a pause of": {"help":"Milliseconds before it starts speaking"},
    "Agents.Start with ArchHub": {"help":"He is there when the app opens"},
    "Agents.Shows as": {"help":"On screen, in the tray, or hidden","presentation":"seg"},
    "Agents.Presence": {"help":"Hidden, a quiet corner, normal, or lively reactions","presentation":"seg"},
    "Agents.Do not disturb": {"help":"He stays quiet and waits for a natural break"},
    "Agents.Persona": {"help":"How he talks; it never changes what he may do"},
    "Agents.Speaks at most": {"help":"Spoken lines per hour; text always works"},
    "Agents.Voice": {"help":"Talk to him and hear him answer"},
    "Agents.Reactions": {"help":"He casts, presents and waves as work moves. Off keeps him still"},
    "Agents.Quiet between reactions": {"help":"He waits this long before reacting again"},
    "Connections.Connect when a program opens": {"help":"ArchHub joins Revit, AutoCAD and Office as they start"},
    "Connections.Revit version": {"help":"Used when more than one is installed"},
    "Connections.AutoCAD version": {"help":"Used when more than one is installed"},
    "Connections.Other Windows apps agents may drive": {"help":"Driven in the background, never with your mouse or screen"},
    "Connections.Let your cloud agents reach this PC": {"help":"Off until you allow it; withdraw any time"},
    "Connections.Publish to ArchHub cloud": {"help":"Off until you allow it; lets your phone see your maps"},
    "Connections.Proxy": {"help":"Leave empty for a direct connection"},
    "Connections.Work offline": {"help":"Uses the cached catalogue and docs; nothing is sent"},
    "Connections.Notify when something needs you": {"help":"Here and on your phone"},
    "Connections.Notify when a task finishes": {"help":"Here and on your phone"},
    "Connections.Every message in my threads": {"help":"Off keeps it to what needs you and what finished"},
    "Connections.Windows notifications": {"help":"Besides the bell in ArchHub"},
    "Connections.Sound": {"help":"A short tone with each notification"},
    "Connections.Quiet hours from": {"help":"Only approvals that would block work come through"},
    "Connections.Quiet hours until": {"help":"Notifications resume"},
    "Account.Photo": {"help":"Shows wherever you appear: header, threads, the You node"},
    "Account.Display name": {"help":"How agents address you"},
    "Account.Your role": {"help":"Agents read it on the You node of every canvas"},
    "Account.App language": {"help":"Menus and labels"},
    "Account.Right-to-left layout": {"help":"Auto turns it on with Arabic","presentation":"seg"},
    "Account.Numbers": {"help":"Digits in labels and answers","presentation":"seg"},
    "Account.Agents reply in": {"help":"Every agent, every thread"},
    "Account.Time zone": {"help":"Schedules and dates use it"},
    "Account.Office policy": {"help":"An office admin can lock values for everyone"},
    "Account.Role for new invites": {"help":"Owner, Admin, Member or Viewer; change it per person after"},
    "Account.Access ends": {"help":"Invites expire on their own"},
    "Account.Public profile": {"help":"Your name and what you publish show on archhub.io › Community"},
    "Account.Profile address": {"help":"archhub.io/u/<this>"},
    "Account.Tell me about installs and comments": {"help":"In the app and by email"},
    "Account.Send replies without asking": {"help":"Off: every post and reply waits for your Approve"},
    "Account.Inbox digest": {"help":"A summary of new messages and leads","presentation":"seg"},
    "Account.Memories in each request": {"help":"How many remembered lines an agent reads per request"},
    "Account.Brain follows your account": {"help":"Every PC and archhub.io read the same memories. Off keeps them on this PC"},
    "Account.Settings follow your account": {"help":"Look, Agents and Connections choices are the same on every PC and on archhub.io. Projects and This PC stay here"},
    "Account.Sync .archhub files": {"help":"Your tasks on your other PCs"},
    "Appearance.Theme": {"help":"Choose the application theme","presentation":"seg"},
    "Appearance.Theme set": {"help":"Forge, Blueprint or Vellum colours; the Appearance node can author more","presentation":"seg"},
    "Appearance.Accent colour": {"help":"Primary actions, selection and running state","presentation":"color"},
    "Appearance.High contrast": {"help":"Stronger text and lines"},
    "Appearance.Panel colour": {"help":"Node cards, inspector and lists","presentation":"color"},
    "Appearance.Canvas colour": {"help":"The ground under the nodes","presentation":"color"},
    "Appearance.Text colour": {"help":"Titles and values","presentation":"color"},
    "Appearance.UI scale": {"help":"Zoom the whole interface. Ctrl + and Ctrl - change it, Ctrl 0 resets","presentation":"step"},
    "Appearance.Text scale": {"help":"Adjust interface text size","presentation":"step"},
    "Appearance.Density": {"help":"Space in rows, tabs and buttons","presentation":"seg"},
    "Appearance.Reduce motion": {"help":"Limit interface animation"},
    "Appearance.Inspector width": {"help":"Drag the panel edge or set it here","presentation":"step"},
    "Appearance.Canvas grid": {"help":"Show the grid when a workflow opens"},
    "Appearance.Snap to grid": {"help":"Nodes land on a 16 px grid when you drop them"},
    "Appearance.Wires": {"help":"Show every wire, only those of the selected node, or none","presentation":"seg"},
    "Appearance.Default zoom": {"help":"Set the starting zoom for a workflow","presentation":"step"},
    "Appearance.Node radius": {"help":"Corner radius of node cards"},
    "Appearance.Row spacing": {"help":"Space between sockets"},
    "Appearance.Wire width": {"help":"Thickness of wires"},
    "Appearance.Event socket colour": {"help":"Task and event sockets","presentation":"color"},
    "Appearance.Number socket colour": {"help":"Number sockets; also \"needs you\"","presentation":"color"},
    "Appearance.File socket colour": {"help":"File sockets and finished steps","presentation":"color"},
    "Appearance.Yes / no socket colour": {"help":"Boolean sockets","presentation":"color"},
}


def preference_settings(function='readControls', args=(), settings=None):
    from .canvas_documents import SESSION_PARAMS
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    settings = settings or JsonFile(profile_directory() / 'settings/settings.json', {})
    function, args, agent_rows = _agent_rows(function, args, settings)
    function, args, whatsapp_rows = _whatsapp_rows(function, args)
    language_controls = (
        ("App language", "language", ("English", "Arabic")),
        ("Right-to-left layout", "rtl", ("Auto", "Always", "Never")),
        ("Agents reply in", "replyLang", tuple(o for o in next(p["options"] for p in SESSION_PARAMS if p["id"] == "reply_in") if o != "Account default")),
        ("Presence status", "profilePresence", ("Available", "Busy", "Away")),
    )
    account_rows = []
    for label, key, options in language_controls:
        identity = "Account." + label
        if args and args[0] == identity and function in ("setAppearance", "resetAppearance"):
            if function == "setAppearance":
                if args[1] not in options:
                    raise ValueError("Choose a listed " + label.lower() + " value.")
                settings.update({key: args[1]})
            else:
                settings.update({}, remove=[key])
            function, args = "readControls", ()
        account_rows.append({"id": identity, "storageKey": key, "page": "Account", "group": "You",
                             "label": label, "type": "choice", "options": list(options), "default": options[0],
                             "value": settings.read().get(key, options[0])})
    profile_text_controls = (
        ("Display name", "profileName", 120, str()),
        ("Your role", "profileRole", 160, str()),
        ("Photo", "profilePhoto", 48000, str()),
    )
    for label, key, limit, initial in profile_text_controls:
        identity = "Account." + label
        if args and args[0] == identity and function in ("setAppearance", "resetAppearance"):
            if function == "setAppearance":
                val = args[1]
                if type(val) is not str or len(val) > limit or any(ord(c) < 32 for c in val):
                    raise ValueError("Choose a valid " + label.lower() + " value.")
                if key == "profilePhoto" and val != "" and not re.fullmatch(r'data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+', val):
                    raise ValueError("Use a cropped JPEG, PNG or WebP image.")
                settings.update({key: val if key == "profilePhoto" else val.strip()})
            else:
                settings.update({}, remove=[key])
            function, args = "readControls", ()
        account_rows.append({"id": identity, "storageKey": key, "page": "Account", "group": "You",
                             "label": label, "type": "text", "default": initial,
                             "value": settings.read().get(key, initial)})
    from .daily_work_nodes import BCF_VERSIONS
    from .nodeslib_v2_engines import IFC_PROJECT_VERSIONS
    from .library_engines import PDF_BASELINE_MISSING, PDF_NATIVE_SHEET_SIZE, PDF_PAPER_FORMATS, PDF_SHEET_SETS
    from .nodeslib_v2_engines import DWG_PROJECT_SETUPS, DWG_VERSIONS
    cad = [("DWG export setup", "dwgSetup", DWG_PROJECT_SETUPS), ("DWG version", "dwgVer", DWG_VERSIONS)]
    for label, storage_key, options in cad:
        if args and args[0] == "Projects." + label and function in ("setAppearance", "resetAppearance"):
            if function == "setAppearance":
                if args[1] not in options:
                    raise ValueError("Choose a listed DWG export value.")
                settings.update({storage_key: args[1]})
            else:
                settings.update({}, remove=[storage_key])
            function, args = "readControls", ()
    def choice(label, key, options):
        return {'id': 'Projects.' + label, 'storageKey': key, 'type': 'choice', 'label': label,
                'options': options, 'default': options[0]}

    def precision(label, key, initial):
        return {'id': 'Projects.' + label, 'storageKey': key, 'type': 'number', 'control': 'range',
                'label': label, 'min': 0, 'max': 3, 'default': initial}

    measurement_rows = [
        choice('Length', 'lenUnit', ['Millimetres', 'Centimetres', 'Metres', 'Feet and inches']),
        precision('Length precision', 'lenDecimals', 0),
        choice('Area', 'areaUnit', ['m²', 'ft²']),
        precision('Area precision', 'areaDecimals', 2),
        precision('Angle precision', 'angleDecimals', 1),
        choice('Dates', 'dateFormat', ['DD/MM/YYYY', 'YYYY-MM-DD', 'MM/DD/YYYY']),
    ]
    for row in measurement_rows:
        key = row['storageKey']
        if args and args[0] == row['id'] and function in ('setAppearance', 'resetAppearance'):
            if function == 'resetAppearance':
                settings.update({}, remove=[key])
            else:
                value = args[1]
                if ('options' in row and value not in row['options']) or (
                        'min' in row and (type(value) is not int or not row['min'] <= value <= row['max'])):
                    raise ValueError('Choose a valid value for ' + row['label'] + '.')
                settings.update({key: value})
            function, args = 'readControls', ()
    preferences = settings.read()
    for row in measurement_rows:
        row.update(page='Projects', group='Units and precision', value=preferences.get(row['storageKey'], row['default']))
    revision_schemes = ('P01, C01 (ISO 19650)', 'A, B, C', 'Rev 0, 1, 2')
    naming_rows = []
    for label, key, default in (
        ('Name pattern', 'namePattern', '<project>-<originator>-<type>-<role>-<nnn>-<YYYY-MM-DD>'),
        ('Originator code', 'originator', 'Office'),
        ('Revisions', 'revScheme', revision_schemes[0]),
        ('Check names before saving', 'nameCheck', True),
    ):
        identity = 'Projects.' + label
        if args and args[0] == identity and function in ('setAppearance', 'resetAppearance'):
            if function == 'resetAppearance':
                settings.update({}, remove=[key])
            else:
                if key in ('namePattern', 'originator'):
                    from .daily_work_nodes import validate_name_component
                    validate_name_component(args[1], pattern=key == 'namePattern')
                elif key == 'revScheme' and args[1] not in revision_schemes:
                    raise ValueError('Choose a listed revision display.')
                elif key == 'nameCheck' and type(args[1]) is not bool:
                    raise ValueError('Choose whether to check names before saving.')
                settings.update({key: args[1]})
            function, args = 'readControls', ()
        naming_rows.append({'id': identity, 'storageKey': key, 'label': label,
                            'type': 'choice' if key == 'revScheme' else 'boolean' if key == 'nameCheck' else 'text',
                            **({'options': list(revision_schemes)} if key == 'revScheme' else {}),
                            'group': 'File naming', 'page': 'Projects', 'default': default,
                            'value': settings.read().get(key, default)})
    title_blocks = ['Not set', 'Office A1 title block', 'Office A0 title block', 'Office A3 title block']
    if args and args[0] == 'Projects.Sheet set' and function in ('setAppearance', 'resetAppearance'):
        if function == 'setAppearance':
            if args[1] == PDF_SHEET_SETS[-1]:
                raise ValueError(PDF_BASELINE_MISSING)
            if args[1] not in PDF_SHEET_SETS:
                raise ValueError('Choose a listed PDF sheet set.')
            settings.update({'pdfSet': args[1]})
        else:
            settings.update({}, remove=['pdfSet'])
        function, args = 'readControls', ()
    if args and args[0] == 'Projects.Sheet size' and function in ('setAppearance', 'resetAppearance'):
        if function == 'setAppearance':
            if not isinstance(args[1], str) or args[1] not in PDF_PAPER_FORMATS:
                raise ValueError('Choose a listed PDF sheet size.')
            settings.update({'sheetSize': args[1]})
        else:
            settings.update({}, remove=['sheetSize'])
        function, args = 'readControls', ()
    if args and args[0] == 'Projects.Title block' and function in ('setAppearance', 'resetAppearance'):
        if function == 'setAppearance':
            if args[1] not in title_blocks:
                raise ValueError('Choose a listed title block.')
            settings.update({'titleBlock': args[1]})
        else:
            settings.update({}, remove=['titleBlock'])
        function, args = 'readControls', ()
    if args and args[0] == 'Projects.IFC export setup' and function in ('setAppearance', 'resetAppearance'):
        if function == 'setAppearance':
            if not isinstance(args[1], str) or any(ord(c) < 32 for c in args[1]):
                raise ValueError('Use one IFC setup name, or leave it empty for the Revit default.')
            settings.update({'ifcSetup': args[1]})
        else:
            settings.update({}, remove=['ifcSetup'])
        function, args = 'readControls', ()
    if args and args[0] == 'Projects.IFC version' and function in ('setAppearance', 'resetAppearance'):
        if function == 'setAppearance':
            if args[1] not in IFC_PROJECT_VERSIONS:
                raise ValueError('Choose IFC4, IFC2x3 or IFC4.3.')
            settings.update({'ifcVersion': args[1]})
        else:
            settings.update({}, remove=['ifcVersion'])
        function, args = 'readControls', ()
    for spec in DECLARED_ROWS:
        if args and args[0] == spec['id'] and function in ('setAppearance', 'resetAppearance'):
            if function == 'setAppearance':
                settings.update({spec['storageKey']: declared_value(spec, args[1])})
            else:
                settings.update({}, remove=[spec['storageKey']])
            function, args = 'readControls', ()
    identity, key = 'Projects.Working subfolder', 'projectWorkingSubfolder'
    if args and args[0] == 'Projects.BCF version' and function in ('setAppearance', 'resetAppearance'):
        if function == 'setAppearance':
            if args[1] not in BCF_VERSIONS:
                raise ValueError('Choose BCF 2.1 or 3.0.')
            settings.update({'bcfVersion': args[1]})
        else:
            settings.update({}, remove=['bcfVersion'])
        function, args = 'readControls', ()
    if function != 'readControls' and args and args[0] == identity:
        if function == 'setAppearance':
            settings.update({key: project_subfolder(args[1])})
        elif function == 'resetAppearance':
            settings.update({}, remove=[key])
        else:
            raise ValueError('Use the declared preference action.')
        result = appearance_settings(settings=settings)
    else:
        result = appearance_settings(function, args, settings)
    parameter = next(row for row in SESSION_PARAMS if row['id'] == 'project_folder')
    row = {'id': identity, 'storageKey': key, 'page': 'Projects', 'group': 'Working folder',
           'label': 'Working subfolder (relative)', 'type': parameter['type'], 'default': parameter['value'],
           'value': settings.read().get(key, parameter['value']),
           'description': 'Relative to the registered project workspace folder. Empty uses its root; an explicit Session node folder wins.'}
    bcf = {'id': 'Projects.BCF version', 'storageKey': 'bcfVersion', 'page': 'Projects', 'group': 'IFC and BCF',
           'label': 'BCF version', 'type': 'choice', 'options': list(BCF_VERSIONS), 'default': BCF_VERSIONS[-1],
           'value': settings.read().get('bcfVersion', BCF_VERSIONS[-1]),
           'description': 'Version written by issue exchange. BCF input is read in its recorded version.'}
    ifc = {'id': 'Projects.IFC version', 'storageKey': 'ifcVersion', 'page': 'Projects', 'group': 'IFC and BCF',
           'label': 'IFC version', 'type': 'choice', 'options': list(IFC_PROJECT_VERSIONS), 'default': IFC_PROJECT_VERSIONS[0],
           'value': settings.read().get('ifcVersion', IFC_PROJECT_VERSIONS[0]),
           'description': 'Version used by IFC export unless its node or wire selects another version.'}
    from .library_engines import LIBRARY_ITEM_ENGINES
    default_setup = LIBRARY_ITEM_ENGINES['file_export_ifc']['params']['setup_name']
    setup = {'id': 'Projects.IFC export setup', 'storageKey': 'ifcSetup', 'page': 'Projects', 'group': 'IFC and BCF',
             'label': 'IFC export setup', 'type': 'text', 'default': default_setup, 'value': settings.read().get('ifcSetup', default_setup),
             'description': 'Exact Revit IFC setup name. Leave empty to use the Revit default.'}
    title_block = {'id': 'Projects.Title block', 'storageKey': 'titleBlock', 'page': 'Projects', 'group': 'Templates',
                   'label': 'Title block', 'description': 'Used when agents create sheets.', 'type': 'choice',
                   'options': title_blocks, 'default': title_blocks[0], 'value': settings.read().get('titleBlock', title_blocks[0])}
    sheet_set = {'id': 'Projects.Sheet set', 'storageKey': 'pdfSet', 'page': 'Projects', 'group': 'Print and PDF',
                 'label': 'Sheet set', 'type': 'choice', 'options': list(PDF_SHEET_SETS), 'default': PDF_SHEET_SETS[0],
                 'disabledOptions': {PDF_SHEET_SETS[-1]: PDF_BASELINE_MISSING},
                 'description': 'What Publish PDF prints by default. ' + PDF_BASELINE_MISSING,
                 'value': settings.read().get('pdfSet', PDF_SHEET_SETS[0])}
    sheet_size = {'id': 'Projects.Sheet size', 'storageKey': 'sheetSize', 'page': 'Projects', 'group': 'Templates',
                  'label': 'Sheet size', 'description': 'Paper size for PDF sets. Use Sheet Size follows each Revit sheet.',
                  'type': 'choice', 'options': list(PDF_PAPER_FORMATS), 'default': PDF_NATIVE_SHEET_SIZE,
                  'value': settings.read().get('sheetSize', PDF_NATIVE_SHEET_SIZE)}
    cad_rows = [{"id": "Projects." + label, "storageKey": storage_key, "page": "Projects", "group": "CAD",
                 "type": "choice", "label": label, "options": list(options), "default": options[0],
                 "value": settings.read().get(storage_key, options[0])} for label, storage_key, options in cad]
    held = settings.read()
    declared = [_live_row({**spec, 'value': held.get(spec['storageKey'], spec['default'])}, held) for spec in DECLARED_ROWS]
    rows = [*result['appearanceSettings'], row, bcf, ifc, setup, title_block, sheet_size, sheet_set, *cad_rows, *measurement_rows, *naming_rows, *account_rows, *agent_rows, *declared, *whatsapp_rows]
    return {**result, 'appearanceSettings': [{**ROW_TEXT.get(item['id'], {}), **item} for item in rows]}


_DRIVES = {'at': 0.0, 'missing': {}}


def active_project_end():
    """The active project's end date in the Project register (settings/workspaces.json), or '' (read only)."""
    from .session_files import profile_directory
    folder = profile_directory() / 'settings'
    try:
        active = json.loads((folder / 'settings.json').read_text(encoding='utf-8-sig')).get('activeWorkspace', '')
        roots = json.loads((folder / 'workspaces.json').read_text(encoding='utf-8-sig')).get('roots', [])
    except (OSError, ValueError, AttributeError):
        return ''
    row = next((r for r in roots if isinstance(r, dict) and r.get('root_id') == active), None)
    return str(row.get('project_end') or '') if row else ''


def _live_row(row, held):
    """A choice that needs one more value says so in its own row and carries that control (row['companion'])."""
    if row['storageKey'] == 'syncFiles':
        import time
        from .session_files import drive_folder
        if time.time() - _DRIVES['at'] > 60:  # the drive apps' folders, read once a minute
            _DRIVES.update(at=time.time(), missing={name: name + ' is not set up on this PC'
                                                    for name in ('OneDrive', 'Google Drive') if drive_folder(name) is None})
        office = str(held.get('officeServer') or '')
        disabled = dict(_DRIVES['missing'])
        if drive_folder('Office server', office) is None:
            disabled['Office server'] = 'Choose the office server folder in this row first'
        return {**row, 'disabledOptions': disabled, 'companion': {
            'kind': 'folder', 'id': 'Account.Office server folder', 'label': 'Office server folder', 'value': office,
            'hint': 'For Office server: a mapped drive such as Z:\\Projects. Your Sessions folder moves into its ArchHub\\Sessions.'}}
    if row['storageKey'] == 'accessEnds':
        end = active_project_end()
        return {**row, 'disabledOptions': {} if end else {'When the project ends': 'Set the project end date in this row first'},
                'companion': {'kind': 'date', 'label': 'Project end date', 'value': end,
                              'hint': 'For When the project ends: saved on the active project in the Project register.'}}
    return row


def _declared(page, group, label, key, kind, default, **extra):
    prefix = 'Account' if page in ('Account', 'Brain') else page
    return {'id': prefix + '.' + label, 'storageKey': key, 'page': page, 'group': group, 'label': label,
            'type': kind, 'default': default, **extra}


def _choices(page, group, label, key, options):
    return _declared(page, group, label, key, 'choice', options[0], options=list(options))


# A row whose owner service is not built shows this plain status instead of a control, and refuses a value.
CLOUD = 'Off: needs the ArchHub cloud service, which does not offer this'
WATCH = 'Off: needs a program watcher, which ArchHub does not have'
DRIVER = 'Off: needs a Windows app driver, which ArchHub does not have'
OFFICE_OPEN, OFFICE_LOCKED = 'Office defaults, I can change them', 'Office policy, locked by the admin'


# Settings rows the design shows in Account, Connections and Projects whose one owner is settings/settings.json
# (scoped User > Workspace > Session like every preference). Each is also a Library 'thing.setting' node, and the
# effective values reach every agent that joins a session (workshop_tasks.handover 'settings').
DECLARED_ROWS = (
    _declared('Connections', 'Outlook', 'Graph runtime setup timeout', 'outlookGraphSetupSeconds', 'number', 180,
              min=30, max=600, step=1, description='Seconds allowed to prepare the pinned Microsoft Graph runtime.'),
    _choices('Account', 'You', 'Numbers', 'numerals', ('123', '١٢٣')),
    _choices('Account', 'You', 'Time zone', 'timezone', ('Asia/Riyadh (GMT+3)', 'Africa/Cairo (GMT+2)', 'Asia/Dubai (GMT+4)', 'UTC')),
    _declared('Account', 'Plan & access', 'Office policy', 'policyLock', 'choice', OFFICE_OPEN, options=[OFFICE_OPEN, OFFICE_LOCKED]),
    _choices('Account', 'Plan & access', 'Role for new invites', 'inviteRole', ('Member', 'Admin')),  # the cloud invites as member or admin only,
    _declared('Account', 'Plan & access', 'Access ends', 'accessEnds', 'choice', 'Never', options=['Never', '30 days', '90 days', 'When the project ends']),
    _declared('Account', 'Community', 'Public profile', 'commProfile', 'boolean', False, unavailable=CLOUD),
    _declared('Account', 'Community', 'Profile address', 'commHandle', 'text', '', pattern=r'[a-z0-9-]{0,40}', unavailable=CLOUD),
    _declared('Account', 'Community', 'Tell me about installs and comments', 'commNotify', 'boolean', True, unavailable=CLOUD),
    _declared('Account', 'Social media', 'Send replies without asking', 'socialAutoSend', 'boolean', False, unavailable=CLOUD),
    _declared('Account', 'Social media', 'Inbox digest', 'socialDigest', 'choice', 'Off', options=['Off', 'Daily', 'Weekly'], unavailable=CLOUD),
    _declared('Account', 'Brain and cloud sync', 'Memories in each request', 'brainContext', 'number', 8, control='range', min=0, max=50),
    _declared('Account', 'Brain and cloud sync', 'Brain follows your account', 'syncBrain', 'boolean', True),
    _declared('Account', 'Brain and cloud sync', 'Settings follow your account', 'syncSettings', 'boolean', True),
    _declared('Account', 'Brain and cloud sync', 'Sync .archhub files', 'syncFiles', 'choice', 'ArchHub account',
              options=['Off', 'ArchHub account', 'Office server', 'OneDrive', 'Google Drive']),
    # The office server folder Sync .archhub files moves the Sessions folder into (set in that row, beside its choice).
    _declared('Account', 'Brain and cloud sync', 'Office server folder', 'officeServer', 'text', '',
              pattern=r'(?:[A-Za-z]:\\[^\x00-\x1f]{0,397})?'),
    _declared('Connections', 'Program options', 'Connect when a program opens', 'autoConnect', 'boolean', True, unavailable=WATCH),
    _choices('Connections', 'Program options', 'Revit version', 'revitVer', ('Newest installed', '2026', '2025', '2024', '2023')),
    _declared('Connections', 'Program options', 'Revit metadata timeout (seconds)',
              'host.broker.installation.metadata_timeout_seconds', 'number', 15, min=1, max=300),
    _choices('Connections', 'Program options', 'AutoCAD version', 'acadVer', ('Newest installed', '2026', '2025', '2024')),
    _declared('Connections', 'Program options', 'Other Windows apps agents may drive', 'uiaApps', 'text', '', pattern=r'[^\x00-\x1f]{0,400}', unavailable=DRIVER),
    _declared('Connections', 'Phone and cloud', 'Let your cloud agents reach this PC', 'cloudReach', 'boolean', False, unavailable=CLOUD),
    _declared('Connections', 'Phone and cloud', 'Publish to ArchHub cloud', 'cloudPublish', 'boolean', False, unavailable=CLOUD),
    _declared('Connections', 'Network', 'Proxy', 'proxy', 'text', '', pattern=r'[^\s@]{0,200}'),  # no user:password@ (secrets never in this file)
    _declared('Connections', 'Network', 'Work offline', 'offline', 'boolean', False),
    _declared('Connections', 'Notifications', 'Notify when something needs you', 'notifyNeeds', 'boolean', True),
    _declared('Connections', 'Notifications', 'Notify when a task finishes', 'notifyDone', 'boolean', True),
    _declared('Connections', 'Notifications', 'Every message in my threads', 'notifyEvery', 'boolean', True),
    _declared('Connections', 'Notifications', 'Windows notifications', 'desktopNotify', 'boolean', False),
    _declared('Connections', 'Notifications', 'Sound', 'sound', 'boolean', False),
    # 23:00-08:00 by default: the window WhatsApp approval pings always kept (one owner for both since WASETTINGS).
    _declared('Connections', 'Notifications', 'Quiet hours from', 'quietFrom', 'choice', '23:00',
              options=['Off', '20:00', '21:00', '22:00', '23:00']),
    _declared('Connections', 'Notifications', 'Quiet hours until', 'quietTo', 'choice', '08:00',
              options=['06:00', '07:00', '08:00', '09:00']),
    # WhatsApp: whatsapp_link, whatsapp_responder, whatsapp_approvals and the bridge read these (one owner value each).
    # ownFile: User values only (the link runs outside any session), never a Workspace or Session scope.
    _declared('Connections', 'WhatsApp', 'Answer by itself', 'waResponder', 'boolean', True, ownFile=True),
    # Fixed in this update at the installed values (WhatsApp owner decision): shown inert, never saved; train 2 makes
    # them persisted owner values.
    _declared('Connections', 'WhatsApp', 'Ask emoji', 'waAskEmoji', 'text', '\U0001F916', ownFile=True,
              fixed='\U0001F916 (fixed in this update)',
              pattern=r'(?![✅❌])[^\s\x00-\x1f]{1,8}'),  # the two approval-decision emoji stay reserved
    _declared('Connections', 'WhatsApp', 'Approvals that still go in quiet hours', 'waUrgent', 'text', 'Send', ownFile=True,
              pattern=r'[^\x00-\x1f]{0,200}'),
    _declared('Connections', 'WhatsApp', 'Notices to you per hour', 'waNoticePerHour', 'number', 6, ownFile=True,
              control='range', min=1, max=60, fixed='6 (fixed in this update)'),
    _declared('Connections', 'WhatsApp', 'Same notice again after (minutes)', 'waNoticeDedupeMin', 'number', 60,
              ownFile=True, control='range', min=1, max=1440, fixed='60 minutes (fixed in this update)'),
    _declared('Connections', 'WhatsApp', 'Your request stays valid for (minutes)', 'waTriggerMin', 'number', 30,
              ownFile=True, control='range', min=1, max=1440, fixed='30 minutes (fixed in this update)'),
    _declared('Connections', 'WhatsApp', 'An Approve stays valid for (seconds)', 'waCardS', 'number', 60,
              ownFile=True, control='range', min=10, max=3600, fixed='60 seconds (fixed in this update)'),
    _choices('Projects', 'Project register', 'Stage', 'projStage', ('Concept', 'Schematic', 'Detailed design', 'Construction documents', 'Tender', 'Construction')),
    _declared('Projects', 'Office standard', 'Office standard folder', 'stdFolder', 'text', '', pattern=r'[^\x00-\x1f]{0,400}'),
    _declared('Projects', 'Office standard', 'Standard website', 'stdSite', 'text', '', pattern=r'[^\s]{0,300}'),
    _choices('Projects', 'Office standard', 'Parameter names', 'paramDict', ('buildingSMART Data Dictionary', 'Office dictionary')),
    _declared('Projects', 'Office standard', 'Knows the Office standard', 'knowsStd', 'boolean', True),
    _declared('Projects', 'Templates', 'Revit template', 'revitTpl', 'text', '', pattern=r'[^\x00-\x1f]{0,400}'),
    _declared('Projects', 'Templates', 'AutoCAD template', 'acadTpl', 'text', '', pattern=r'[^\x00-\x1f]{0,400}'),
    _choices('Projects', 'Templates', 'Drawing labels', 'drawLang', ('English', 'Arabic', 'English above Arabic')),
    _choices('Projects', 'Templates', 'Model detail', 'lod', ('LOD 300', 'LOD 200', 'LOD 350', 'LOD 400')),
    _choices('Projects', 'Templates', 'Coordinates', 'coords', ('Shared coordinates', 'Project base point')),
    _declared('Projects', 'Location', 'Survey point east', 'surveyE', 'text', '0', pattern=r'-?\d{0,9}(\.\d{0,4})?'),
    _declared('Projects', 'Location', 'Survey point north', 'surveyN', 'text', '0', pattern=r'-?\d{0,9}(\.\d{0,4})?'),
    _declared('Projects', 'Location', 'Survey point elevation', 'surveyElev', 'text', '0', pattern=r'-?\d{0,6}(\.\d{0,4})?'),
    _declared('Projects', 'Location', 'Angle to true north', 'gridNorth', 'number', 0, control='range', min=0, max=359),
    _declared('Projects', 'Revit worksharing', 'Central model folder', 'centralPath', 'text', '', pattern=r'[^\x00-\x1f]{0,400}'),
    _declared('Projects', 'Revit worksharing', 'Sync with central every', 'syncEvery', 'number', 30, control='range', min=5, max=240),
    _declared('Projects', 'Revit worksharing', 'Give back borrowed elements on sync', 'relinquish', 'boolean', True),
    _choices('Projects', 'Print and PDF', 'Pen table', 'ctb', ('Office monochrome.ctb', 'Office colour.ctb', 'None')),
    _choices('Projects', 'Print and PDF', 'Default scale', 'defaultScale', ('1:100', '1:50', '1:200', '1:500')),
    _choices('Projects', 'CAD', 'Layer standard', 'layerStd', ('Office layers (AIA based)', 'ISO 13567')),
    _choices('Projects', 'CAD', 'Colour to lineweight', 'colorWeight', ('Office colour to lineweight', 'AutoCAD default')),
    _declared('Projects', 'CDE folders', 'Projects folder', 'cdeRoot', 'text', '', pattern=r'[^\x00-\x1f]{0,400}'),
    _choices('Projects', 'CDE folders', 'Folder order', 'cdeOrder', ('State, then data type, then discipline (ISO 19650)', 'State, then discipline, then data type')),
    _declared('Projects', 'CDE folders', 'Discipline codes', 'disciplines', 'text', 'A, S, M, E, P', pattern=r'[A-Z, ]{0,120}'),
)


def declared_value(spec, value):
    """A value outside the row's declared type, options, range or pattern is refused, never stored."""
    kind = spec['type']
    if spec.get('unavailable'):
        raise ValueError(spec['label'] + ': ' + spec['unavailable'] + '.')
    if spec.get('fixed'):  # held at the installed value in this update: refused, so the default stands
        raise ValueError(spec['label'] + ': ' + spec['fixed'] + '.')
    if kind == 'boolean' and type(value) is bool:
        return value
    if kind == 'choice' and value in spec.get('disabledOptions', {}):
        raise ValueError(spec['label'] + ': ' + spec['disabledOptions'][value] + '.')
    if kind == 'choice' and value in spec['options']:
        return value
    if kind == 'number' and type(value) is int and spec['min'] <= value <= spec['max']:
        return value
    if kind == 'text' and type(value) is str and re.fullmatch(spec.get('pattern', r'[^\x00-\x1f]{0,400}'), value.strip()):
        return value.strip()
    raise ValueError('Choose a valid value for ' + spec['label'] + '.')


def declared_settings(document=None):
    """The effective declared rows for a conversation (Session > Workspace > User), keyed by Settings page and label."""
    scope = preference_scope(document)
    level = 'Session' if scope.document else 'Workspace' if scope.workspace else 'User'
    values = scope.effective(level)
    shown = {}
    for spec in DECLARED_ROWS:
        held = whatsapp_settings() if spec.get('ownFile') else {}  # User-only rows are never scoped
        shown.setdefault(spec['page'], {})[spec['label']] = held[spec['storageKey']] if spec.get('ownFile') else values.get(spec['id'], spec['default'])
    return shown


def _local(req):
    return (req.host or '').rsplit(':', 1)[0].strip('[]') in ('localhost', '127.0.0.1', '::1')


def apply_network_settings():
    """Settings › Connections › Network for every urllib request this process makes (the default opener).

    Work offline refuses any host but this PC; Proxy routes the others through the proxy. Local brokers stay direct."""
    from urllib.error import URLError
    from urllib.request import BaseHandler, ProxyHandler, build_opener, install_opener

    class Offline(BaseHandler):
        handler_order = 100

        def http_open(self, req):
            if not _local(req):
                raise URLError('Work offline is on (Settings › Connections › Network); nothing is sent.')
        https_open = http_open

    class Proxy(ProxyHandler):
        def proxy_open(self, req, proxy, type):
            return None if _local(req) else super().proxy_open(req, proxy, type)

    offline, proxy = declared_setting('Connections.Work offline'), declared_setting('Connections.Proxy')
    if not re.fullmatch(r'https?://[A-Za-z0-9.\-]+(:\d{1,5})?/?', proxy):
        proxy = ''  # a half-typed or empty address keeps direct connections
    handlers = ([Offline()] if offline else []) + ([Proxy({'http': proxy, 'https': proxy})] if proxy else [])
    install_opener(build_opener(*handlers) if handlers else None)
    return {'offline': offline, 'proxy': proxy}


def quiet_hours(start, end, now):
    """Quiet hours from start until end ('HH:MM'), across midnight when start is later than end; 'Off' is never quiet."""
    return start != 'Off' and ((start <= now or now < end) if start > end else start <= now < end)


def declared_values(held, page):
    """One page's declared rows from an already-read settings file (Everywhere values), keyed by label."""
    return {spec['label']: held.get(spec['storageKey'], spec['default']) for spec in DECLARED_ROWS if spec['page'] == page}


def whatsapp_bridge_settings():
    """(this owner's file, the WhatsApp rows' defaults): the bridge reads the same values itself, per use."""
    from .session_files import profile_directory
    return (str(profile_directory() / 'settings/settings.json'),
            {spec['storageKey']: spec['default'] for spec in DECLARED_ROWS if spec['group'] == 'WhatsApp'})


def whatsapp_bridge_ranges():
    """The WhatsApp number rows' declared ranges ({storageKey: [min, max]}): the bridge refuses a value outside them."""
    return {spec['storageKey']: [spec['min'], spec['max']] for spec in DECLARED_ROWS
            if spec['group'] == 'WhatsApp' and 'min' in spec and 'max' in spec}


def whatsapp_settings(snapshot=None):
    """The WhatsApp rows' User values in one read, keyed by storageKey (the whatsapp_* owners). snapshot: the settings
    file already read by the caller (whatsapp_link._live), so every value comes from that one read."""
    if snapshot is not None:
        held = snapshot
    else:
        try:  # a read only: no settings file is created for it
            held = json.loads(Path(whatsapp_bridge_settings()[0]).read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            held = {}
    held = held if isinstance(held, dict) else {}
    def checked(spec, value):  # a hand-edited value outside the row's type or range counts as unset
        if spec.get('fixed') and spec['type'] == 'number':
            # Held at the installed value in this update: a stricter value he saved before still holds, never a wider one
            # (fewer notices, shorter windows; for the dedupe minutes, a longer gap).
            try:
                saved = declared_value({**spec, 'fixed': ''}, value)
            except ValueError:
                return spec['default']
            return max(saved, spec['default']) if spec['storageKey'] == 'waNoticeDedupeMin' else min(saved, spec['default'])
        try:
            return declared_value(spec, value)
        except ValueError:
            return spec['default']
    return {spec['storageKey']: checked(spec, held.get(spec['storageKey'], spec['default']))
            for spec in DECLARED_ROWS if spec['group'] == 'WhatsApp'}


# The responder's agents in order while router.json agents.Responder.routes names none.
WHATSAPP_ROWS_NODE = {'id': 'settings.whatsapp', 'params': {'channel': '', 'followups': False}}  # the own-file rows' defaults
_WA_ROWS = WHATSAPP_ROWS_NODE['params']
RESPONDER_ROUTES = ('local-cli/copilot', 'local-cli/claude', 'local-cli/codex',
                    'local-cli/gemini')


def responder_routes():
    """Who answers WhatsApp, in order: router.json agents.Responder.routes (the Models owner), else RESPONDER_ROUTES."""
    try:
        routes = (read_router_settings()['agents'].get('Responder') or {}).get('routes')
    except ValueError:
        routes = None
    return list(routes) if routes else list(RESPONDER_ROUTES)


WHATSAPP_OWN_ROWS = tuple(spec['id'] for spec in DECLARED_ROWS if spec['group'] == 'WhatsApp') + (
    'Connections.Your channel', 'Connections.Answer replies to agent messages',
    'Connections.Who answers, in order')  # User only: written straight to their owners, never scoped


def _whatsapp_rows(function, args):
    """Rows held by their own owners: the channel and the follow-up grant (whatsapp_link, channel.json on his account)
    and who answers (router.json agents.Responder). Each is also a thing.setting node, like every row."""
    from . import whatsapp_link
    acted = function in ('setAppearance', 'resetAppearance') and bool(args)
    if acted and args[0] == 'Connections.Your channel':
        if function == 'setAppearance':
            whatsapp_link.set_channel(str(args[1])) if args[1] else whatsapp_link.clear_channel()
        else:
            whatsapp_link.clear_channel()
        whatsapp_link.keep_on_account()
        function, args = 'readControls', ()
    elif acted and args[0] == 'Connections.Answer replies to agent messages':
        if function == 'setAppearance' and args[1] is not False:
            raise ValueError('Answer replies to agent messages: turn it on by asking in your WhatsApp channel.')
        whatsapp_link.allow_followups('')
        whatsapp_link.keep_on_account()
        function, args = 'readControls', ()
    elif acted and args[0] == 'Connections.Who answers, in order':
        routes = [part.strip() for part in str(args[1]).split(',') if part.strip()] if function == 'setAppearance' else []
        if len(routes) > 8 or any(not re.fullmatch(r'[A-Za-z0-9_./:-]{1,200}', route) for route in routes):
            raise ValueError('Who answers: up to eight agents or model routes, separated by commas.')
        with _ROUTER_LOCK:
            agents = read_router_settings()['agents']
            profile = {k: v for k, v in (agents.get('Responder') or {}).items() if k != 'routes'}
            if routes:
                profile['routes'] = routes
            agents = {k: v for k, v in agents.items() if k != 'Responder'}
            SettingsOwner.setRouterSettings(None, {'agents': {**agents, **({'Responder': profile} if profile else {})}})
        function, args = 'readControls', ()
    try:
        chats = whatsapp_link.chats()
    except Exception:  # noqa: BLE001 - no link store yet: only the saved channel is offered
        chats = []
    own = whatsapp_link.channel()
    options = [''] + [row['chat_id'] for row in chats if row['chat_id'] != own] + ([own] if own else [])
    labels = {'': 'None', **{row['chat_id']: row['title'] or (row['senders'] or [row['chat_id'].split('@')[0]])[0]
                             for row in chats}}
    base = {'page': 'Connections', 'group': 'WhatsApp', 'ownFile': True}  # never a settings.json key (PreferenceScope)
    rows = [
        {**base, 'id': 'Connections.Your channel', 'storageKey': 'waChannel', 'label': 'Your channel', 'type': 'choice',
         'options': options, 'optionLabels': labels, 'default': _WA_ROWS['channel'], 'value': own,
         'description': 'Your own messages in this chat instruct your agents; approvals arrive here.'},
        {**base, 'id': 'Connections.Answer replies to agent messages', 'storageKey': 'waFollowups',
         'label': 'Answer replies to agent messages', 'type': 'boolean', 'default': _WA_ROWS['followups'],
         'value': bool(whatsapp_link.followups_grant()),
         'description': 'Granted by your own message in your channel. Turn it off here to stop it.'},
        {**base, 'id': 'Connections.Who answers, in order', 'storageKey': 'waResponders', 'label': 'Who answers, in order',
         'type': 'text', 'default': ', '.join(RESPONDER_ROUTES), 'value': ', '.join(responder_routes()),
         'pattern': r'[A-Za-z0-9_./:, -]{0,1800}',
         'description': 'Agents or model routes, separated by commas; the first that answers replies (WhatsApp and Telegram).'}]
    return function, args, rows


def declared_setting(identity):
    """One declared row's User value, read from the owner file (for owners outside a conversation)."""
    from .session_files import profile_directory
    spec = next(row for row in DECLARED_ROWS if row['id'] == identity)
    try:  # a read only: no settings file is created for it
        held = json.loads((profile_directory() / 'settings/settings.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        held = {}
    return held.get(spec['storageKey'], spec['default']) if isinstance(held, dict) else spec['default']


def settings_zone():
    """Settings › Account › Time zone as a tzinfo: schedules fire, and shown times read, in it."""
    label = declared_setting('Account.Time zone')
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(label.split(' ')[0])
    except Exception:  # a PC without the tz database: the label's own GMT offset
        from datetime import timedelta
        offset = re.search(r'GMT([+-]\d+)', label)
        return timezone(timedelta(hours=int(offset.group(1)))) if offset else timezone.utc

def preference_setting(identity):
    row = next((row for row in preference_settings()['appearanceSettings'] if row['id'] == identity), None)
    if row is None:
        raise ValueError('This Settings row no longer exists: %s' % identity)
    return row


def appearance_setting(identity):
    row = next((row for row in appearance_settings()['appearanceSettings'] if row['id'] == identity), None)
    if row is None:
        raise ValueError('This Settings row no longer exists: %s' % identity)
    return row


_APPLICATION_SETTING_SPECS = {
    "stale_claim_after_idle_minutes": ("number", {"min": 1, "max": 1440, "step": 1}),
    "archive_after_idle_days": ("number", {"min": 1, "max": 3650, "step": 1}),
    "tick_cadence_minutes": ("number", {"min": 1, "max": 1440, "step": 1}),
    "auto_resume": ("boolean", {"min": 0, "max": 1, "step": 1}),
    "resume_max_attempts": ("number", {"min": 1, "max": 10, "step": 1}),
    "backup_count": ("number", {"min": 1, "max": 100, "step": 1}),
    "backup_budget_bytes": ("number", {"min": 1048576, "max": 1099511627776, "step": 1048576}),
    "recovery_timeout_seconds": ("number", {"min": 1, "max": 3600, "step": 1}),
    "instance_retry_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "preflight_database_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "broker_start_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "home_load_ms": ("number", {"min": 1000, "max": 300000, "step": 1000}),
    "assistant_setup_ms": ("number", {"min": 1000, "max": 10000, "step": 1000}),
    "refusal_poll_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "quit_watchdog_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "account_http_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "program_wait_ms": ("number", {"min": 500, "max": 60000, "step": 500}),
    "session_minimum_validity_seconds": ("number", {"min": 1, "max": 3600, "step": 1}),
    "session_poll_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "worker_join_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "host_stop_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "host_cancel_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "mutation_poll_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "desktop_refresh_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "archive_step_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "cloud_shutdown_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "update_shutdown_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "export_release_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "toast_visible_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "voice_hold_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "model_request_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "model_cli_request_ms": ("number", {"min": 1, "max": 3600000, "step": 1}),
    "keep_running_in_tray": ("boolean", {"min": 0, "max": 1, "step": 1}),
    "update_check_interval_minutes": ("number", {"min": 1, "max": 1440, "step": 1}),
    "update_idle_minutes": ("number", {"min": 1, "max": 1440, "step": 1}),
    "update_auto_apply_on_quit": ("boolean", {"min": 0, "max": 1, "step": 1}),
    "update_preview_channel": ("boolean", {"min": 0, "max": 1, "step": 1}),
    "update_install_when_idle": ("boolean", {"min": 0, "max": 1, "step": 1}),
    "forget_idle_agents_hours": ("number", {"min": 1, "max": 72, "step": 1}),
    "log_keep_days": ("number", {"min": 1, "max": 90, "step": 1}),
    "cache_limit_gb": ("number", {"min": 1, "max": 32, "step": 1}),
    "conversation_retention_days": ("number", {"min": 0, "max": 3650, "step": 1}),  # 0 = Keep: never archived
}

def read_only_workspace_roots(settings_dir) -> list:
    """Workspaces the user set read-only for agents (settings/workspaces.json 'readOnly'); hook_decision reads this.
    An unreadable file means no read-only workspace: the switch is his, and off never blocks."""
    try:
        rows = json.loads((Path(settings_dir) / 'workspaces.json').read_text(encoding='utf-8')).get('roots') or []
    except (OSError, ValueError, AttributeError):
        return []
    return [Path(row['path']) for row in rows if isinstance(row, dict) and row.get('readOnly') is True and row.get('path')]


def read_workspace_roots(settings_dir):
    """Read registered workspace metadata for hooks through the Settings owner."""
    try:
        held = json.loads((Path(settings_dir) / 'workspaces.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    rows = held.get('roots') if isinstance(held, dict) else None
    return rows if isinstance(rows, list) else []


def workspace_access(function, args, workspaces):
    """Settings > This PC > Read-only for agents: one switch per registered workspace, in its workspaces.json row."""
    if function == 'setWorkspaceCloudBindings':
        from uuid import UUID
        from .canvas_documents import locked
        if (len(args) != 2 or type(args[0]) is not str or type(args[1]) is not dict
                or not args[1] or set(args[1]) - {'cloud_paths', 'cloud_models'}):
            raise ValueError('Choose a registered workspace and cloud paths or model GUIDs.')
        values = args[1]
        for key, items in values.items():
            if type(items) is not list or len(items) > 100:
                raise ValueError('Use a list of at most 100 cloud paths or models.')
            for item in items:
                if key == 'cloud_paths':
                    if (type(item) is not str or len(item) > 2048 or item != item.strip()
                            or not re.fullmatch(r'(?:Autodesk Docs|BIM 360)://[^\s/\\][^\r\n]*', item, re.I)
                            or any(part in ('.', '..') for part in item.replace('\\', '/').split('/'))):
                        raise ValueError('Use Autodesk Docs:// or BIM 360:// path prefixes including the project name.')
                else:
                    if (type(item) is not dict or not item.get('model_guid')
                            or set(item) - {'project_guid', 'model_guid'}):
                        raise ValueError('Each cloud model needs a model_guid and optional project_guid.')
                    try:
                        if any(type(value) is not str or not UUID(value).int for value in item.values()):
                            raise ValueError()
                    except (ValueError, AttributeError):
                        raise ValueError('Use valid, non-empty cloud model and project GUIDs.') from None
        with workspaces.lock, locked(workspaces.path):
            held = workspaces.read()
            matches = [r for r in held.get('roots', []) if args[0] == r.get('root_id', r.get('id'))
                       and r.get('state') == 'registered']
            if len(matches) != 1:
                raise ValueError('Choose one registered workspace. Refresh Settings.')
            matches[0].update(values)
            workspaces.write(held)
    elif function == 'setWorkspaceReadOnly':
        if len(args) != 2 or type(args[0]) is not str or type(args[1]) is not bool:
            raise ValueError('Choose a registered workspace and on or off.')
        with workspaces.lock:
            held = workspaces.read()
            row = next((r for r in held.get('roots', []) if args[0] in (r.get('root_id'), r.get('id'))), None)
            if row is None:
                raise ValueError('This workspace is no longer registered. Refresh Settings.')
            if args[1]:
                row['readOnly'] = True
            else:
                row.pop('readOnly', None)
            workspaces.write(held)
        follow_settings_files()
    elif function not in ('readWorkspaceAccess', 'readWorkspaceCloudBindings'):
        raise ValueError('Use a declared workspace access action.')
    rows = workspaces.read().get('roots', [])
    if function in ('readWorkspaceCloudBindings', 'setWorkspaceCloudBindings'):
        return {'workspaceCloudBindings': {r.get('root_id', r.get('id')):
                {'cloud_paths': r.get('cloud_paths', []), 'cloud_models': r.get('cloud_models', [])}
                for r in rows if r.get('state') == 'registered'}}
    return {'readOnlyWorkspaces': [r.get('root_id', r.get('id')) for r in rows if r.get('readOnly') is True]}


BACKUP_TARGETS = ('This PC', 'Office server', 'OneDrive', 'Google Drive')


def maintenance_settings(function, args, settings, state_dir):
    """Settings › This PC › The app: where backups go, Back up now and Export diagnostics (pc_maintenance does the work).
    The choices live in the Settings owner file under 'maintenance'."""
    from . import pc_maintenance
    held = settings.read().get('maintenance', {})
    held = held if isinstance(held, dict) else {}
    if function == 'setMaintenance':
        if len(args) != 2 or args[0] not in ('backupTo', 'backupDir'):
            raise ValueError('Choose Back up to or Backup folder.')
        key, value = args
        if key == 'backupTo' and value not in BACKUP_TARGETS:
            raise ValueError('Choose a listed backup place.')
        if key == 'backupDir' and (type(value) is not str or len(value) > 4096 or (value and not Path(value).is_dir())):
            raise ValueError('Choose an existing folder for backups.')
        held = {**held, key: value}
        settings.update({'maintenance': held})
    elif function == 'backUpNow':
        from .session_files import sessions_directory
        target = pc_maintenance.backup_destination(held.get('backupTo', 'This PC'), held.get('backupDir') or None,
                                                   state_dir=state_dir)
        done = pc_maintenance.back_up_now(state_dir, sessions_directory(), target)
        held = {**held, 'lastBackup': {'path': done['path'], 'at': datetime.now(timezone.utc).isoformat()}}
        settings.update({'maintenance': held})
    elif function == 'exportDiagnostics':
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
        done = pc_maintenance.export_diagnostics(state_dir, Path(state_dir) / 'Diagnostics' / ('archhub-diagnostics-%s.zip' % stamp))
        return {'maintenance': {**held, 'diagnostics': done['path']}}
    elif function != 'readMaintenance':
        raise ValueError('Use a declared maintenance action.')
    return {'maintenance': {'backupTo': held.get('backupTo', 'This PC'), 'backupDir': held.get('backupDir', ''),
                            'defaultBackupDir': str(Path(state_dir) / 'Backups'), 'lastBackup': held.get('lastBackup')}}


def _application_setting_default(key: str) -> int:
    from .library_engines import LIBRARY_ITEM_ENGINES
    value = LIBRARY_ITEM_ENGINES['tool_workshop']['params'][key]
    return int(value)


THEME = {
    'bg': '#0e0e11',
    'bg_panel': '#15151a',
    'bg_soft': '#1c1c23',
    'bg_hover': '#22222a',
    'bg_deep': '#0a0a0d',
    'bg_canvas': '#0e0e11',
    'bg_raised': '#1d1d22',
    'bg_ink': '#18181e',
    'ink': '#ece8e0',
    'ink_soft': '#9b938a',
    'ink_muted': '#8b837a',
    'ink_dim': '#8a837c',
    'on_fill': '#180f08',
    'line': '#26262e',
    'line_soft': '#1e1e24',
    'line_hair': '#1a1a20',
    'accent': '#d97757',
    'accent_soft': '#3a2018',
    'accent_dim': '#2a1812',
    'accent_hi': '#e8896a',
    'accent_press': '#a04832',
    'ok': '#7ec18e',
    'warn': '#e5b25a',
    'err': '#e6705f',
    'cyan': '#5fb3b3',
    'purple': '#a98cd6',
    'blue': '#7898d6',
    'l_bg': '#f7f4ee',
    'l_bg_panel': '#fbf9f4',
    'l_bg_soft': '#efeae0',
    'l_ink': '#1a1612',
    'l_ink_soft': '#6b6256',
    'l_ink_muted': '#9a9183',
    'l_line': '#e3ddd0',
    'l_accent': '#c96442',
}

def keyboard_settings(function='readKeybindings', args=(), settings=None):
    """One override map; invalid saved keyboard data never hides other Settings owners."""
    from .command_registry import STUDIO_COMMANDS, KEYBOARD_ALIASES
    from .nograph_server import JsonFile
    settings = settings or JsonFile(state_directory() / 'settings/settings.json', {})
    if type(args) not in (list, tuple):
        raise ValueError('Use a list of keyboard settings arguments.')
    commands = {row['id']: row for row in STUDIO_COMMANDS if row.get('shortcut') and row['id'] not in KEYBOARD_ALIASES
                and 'tray' not in row['contexts']}
    contexts = {id: set(row['contexts']) for id, row in commands.items()}
    for alias, id in KEYBOARD_ALIASES.items():
        if id in contexts:
            contexts[id].update(next(row['contexts'] for row in STUDIO_COMMANDS if row['id'] == alias))

    def normalized(value):
        if type(value) is not str or len(value) > 64:
            raise ValueError('Use a keyboard shortcut of at most 64 characters.')
        if not value:
            return ''
        parts = value.split(' ')
        modifiers, key = parts[:-1], parts[-1]
        if modifiers != [name for name in ('Ctrl', 'Shift', 'Alt') if name in modifiers]:
            raise ValueError('Use Ctrl, Shift and Alt once each, before the key.')
        key = {'Del': 'Delete', 'Esc': 'Escape'}.get(key, key)
        if not (len(key) == 1 and key.isascii() and key.isprintable() or
                re.fullmatch(r'F(?:[1-9]|1[0-9]|2[0-4])|Delete|Backspace|Enter|Home|End|PageUp|PageDown|Insert', key)):
            raise ValueError('Choose one letter, number, function key or navigation key.')
        if len(key) == 1:
            key = key.upper()
        chord = ' '.join([*modifiers, key])
        if chord in ('Alt F4', 'Ctrl Alt Delete', 'Ctrl Shift Escape', 'Ctrl Shift >', 'Ctrl Shift .',
                     'Ctrl +', 'Ctrl =', 'Ctrl Shift +', 'Ctrl -', 'Ctrl 0', 'Shift !', 'Shift 1',
                     'F6', '/', '+', '=', '-', '0', 'I', 'U'):
            raise ValueError('That shortcut is reserved by system, navigation or zoom controls.')
        return chord

    defaults = {id: normalized(row['shortcut']) for id, row in commands.items()}

    def checked(values):
        if type(values) is not dict or len(values) > len(commands) or any(id not in commands for id in values):
            raise ValueError('Choose a registered keyboard action.')
        result = {id: normalized(chord) for id, chord in values.items()}
        effective = {**defaults, **result}
        ids = list(commands)
        for index, left in enumerate(ids):
            for right in ids[index + 1:]:
                overlap = bool(contexts[left] & contexts[right] or (contexts[left] | contexts[right]) & {'navigation', 'session', 'canvas'})
                default_pair = effective[left] == defaults[left] and effective[right] == defaults[right]
                if effective[left] and effective[left] == effective[right] and overlap and not default_pair:
                    raise ValueError('That shortcut already runs ' + commands[right]['label'] + '.')
        return result

    def present(values, error=''):
        return {'keybindings': values, 'keyboardError': error, 'keyboardCommands': [
            {'id': id, 'label': row['label'], 'contexts': sorted(contexts[id]),
             'default': defaults[id], 'value': values.get(id, defaults[id]), 'changed': id in values}
            for id, row in commands.items()]}

    with settings.lock:
        if function == 'resetKeybindings':
            if args:
                raise ValueError('Reset keyboard shortcuts takes no values.')
            settings.update({'keybindings': {}})
            return present({})
        try:
            held = checked(settings.read().get('keybindings', {}))
        except ValueError as failed:
            if function != 'readKeybindings':
                raise
            return present({}, 'Saved keyboard shortcuts could not be read. Defaults are active; use Reset all shortcuts. ' + str(failed))
        if function == 'readKeybindings':
            return present(held)
        if function != 'setKeybinding' or len(args) != 2 or type(args[0]) is not str or args[0] not in commands:
            raise ValueError('Choose a registered keyboard action and its shortcut.')
        id, value = args
        changes = dict(held)
        if value is None:
            changes.pop(id, None)
        else:
            changes[id] = value
        changes = checked(changes)
        settings.update({'keybindings': changes})
        return present(changes)


"""Draft addition to the existing Settings owner; no new persistent store."""
class _PreferenceValues:
    def __init__(self, values):
        self.values = dict(values)
        self.lock = threading.RLock()

    def read(self):
        return dict(self.values)

    def update(self, changes, remove=()):
        self.values.update(changes)
        for key in remove:
            self.values.pop(key, None)
        return self.read()


class SettingsDestinationChanged(ValueError):
    pass


def approvals_action(owner, function, args):
    from .hook_decision import ACTION_CLASSES, _under, approval_scope, read_permissions, revoke_rule

    from .hook_decision import APPROVED_UP_FRONT
    sizes = {'readApprovals': 0, 'setApprovals': 2, 'setApprovalsLock': 1, 'revokeApprovalRule': 1,
             'setProjectApproved': 2, 'setStandingApproval': 4}
    if not isinstance(args, list) or len(args) != sizes[function]:
        raise ValueError('Use the declared arguments for this Approvals action.')
    path = owner.settings.path.with_name('permissions.json')
    if function == 'setStandingApproval':
        from .nograph_server import _server_set_standing_approval
        _server_set_standing_approval(*args, path=path)
    elif function == 'setApprovals':
        level, value = args
        scopes = {'Everywhere': 'User', 'Project': 'Workspace', 'Session': 'Session'}
        if scopes.get(level) != owner.selected() or value not in RUN_MODES:
            raise ValueError('Select the approval scope and an available mode.')
        owner.change({RUN_MODE_ROW: value})
    elif function == 'setApprovalsLock':
        if owner.selected() != 'User' or type(args[0]) is not bool:
            raise ValueError('Set the approval lock at Everywhere.')
        office = _active_office()
        if office.get('role') not in ('owner', 'admin'):
            raise ValueError('Only an office owner or admin can change the approval lock.')
        from .hook_decision import RUN_MODE_KEY
        endpoint = '/v1/companies/{company_id}/policy'.format(company_id=quote(office['id'], safe=''))
        policy = cloud_call('GET', endpoint)
        mode = read_permissions(path=path)['runMode']
        values = {**policy['values'], RUN_MODE_LOCK_KEY: args[0], RUN_MODE_KEY: mode}
        updated = cloud_call('PUT', endpoint, {'locked': policy['locked'], 'values': values})
        apply_office_policy(updated, office['role'], owner.settings)
    elif function == 'revokeApprovalRule':
        revoke_rule(args[0], path=path)
    elif function == 'setProjectApproved':
        # "Approve up front" on one project (Home > Projects or Settings > Approvals): that project's own run mode, the
        # same Project level of the scope chain setApprovals writes; off returns it to whatever Everywhere says.
        project, on = args
        if type(project) is not str or type(on) is not bool:
            raise ValueError('Name the project and whether it is approved up front.')
        from .canvas_documents import locked
        with owner.workspaces.lock, locked(owner.workspaces.path):
            held = owner.workspaces.read()
            row = next((r for r in held.get('roots') or [] if r.get('root_id', r.get('id')) == project), None)
            if row is None:
                raise ValueError('That project is not registered any more. Refresh and retry.')
            settings = dict(row.get('settings') or {})
            if on:
                settings[RUN_MODE_ROW] = APPROVED_UP_FRONT
            elif settings.get(RUN_MODE_ROW) == APPROVED_UP_FRONT:
                settings.pop(RUN_MODE_ROW)
            row['settings'] = settings
            owner.workspaces.write(held)
    values = read_permissions(path=path)
    selected = owner.selected()
    registered = owner.workspaces.read().get('roots') or []
    projects = [{'id': r.get('root_id', r.get('id')),  # the name he reads: his label, else the folder name, never an id
                 'name': r.get('label') or r.get('name') or Path(str(r.get('path') or '')).name or 'Unnamed folder',
                 'approved': (r.get('settings') or {}).get(RUN_MODE_ROW) == APPROVED_UP_FRONT,
                 'workspaceChain': [row.get('root_id', row.get('id')) for row in sorted(registered, key=lambda row: len(str(row.get('path') or '')))
                                    if row.get('path') and r.get('path') and _under(Path(r['path']), Path(row['path']))]}
                for r in registered if r.get('root_id', r.get('id'))]
    return {**approval_scope(owner.document, None), 'locked': values['runModeLocked'],
            'canLock': owner.settings.read().get('officePolicy', {}).get('admin') is True,
            'selectedMode': owner.effective(selected).get(RUN_MODE_ROW, values['runMode']),
            'modes': list(RUN_MODES), 'alwaysAllow': values['allow'], 'projects': projects,
            'standing': values['standing'],
            'actionClasses': list(ACTION_CLASSES)}


class PreferenceScope:
    """Scope resolution over the three existing owners: Settings, workspaces and the open file."""
    SCOPES = ('User', 'Workspace', 'Session')

    def __init__(self, settings, workspaces, path='', workspace='', document=None, *, current_path=None):
        self.settings, self.workspaces, self.path = settings, workspaces, path
        self._current_path = current_path
        rows = preference_settings(settings=settings)['appearanceSettings']
        self.keys = {row['id']: row['storageKey'] for row in rows if not row.get('ownFile')}
        self.keyboard = {'Keyboard.' + row['id'] for row in keyboard_settings(settings=_PreferenceValues({}))['keyboardCommands']}
        from .session_files import read_document
        try:
            self.document = document if document is not None else read_document(path) if path else None
        except (OSError, ValueError):
            self.document = None
        props = (self.document or {}).get('properties') or {}
        wanted = workspace or props.get('project') or ('' if self.document else settings.read().get('activeWorkspace', ''))
        self.context_workspace = wanted
        self.workspace = wanted if any(row.get('root_id', row.get('id')) == wanted for row in workspaces.read()['roots']) else ''
        self.binding = self.destination()

    def destination(self):
        import hashlib
        row = next((row for row in self.workspaces.read()['roots']
                    if row.get('root_id', row.get('id')) == self.context_workspace), None)
        identity = {key: row.get(key) for key in ('root_id', 'id', 'path', 'identity')} if row else None
        return {'scope': self.settings.read().get('settingsScope', 'User'),
                'workspace': self.context_workspace, 'session': (self.document or {}).get('id', ''),
                'workspaceIdentity': hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()}

    def assert_destination(self, expected=None, *, require_available=True):
        expected = self.binding if expected is None else expected
        everywhere = type(expected) is dict and expected.get('scope') == 'User'
        try:
            if not everywhere and (self.path or self.document is None):
                from .session_files import SessionFiles
                active = self._current_path() if self._current_path is not None else SessionFiles().current_path()
                if (Path(active) if active else None) != (Path(self.path) if self.path else None):
                    raise ValueError('The active session changed. Refresh Settings and choose its scope again.')
            current = PreferenceScope(self.settings, self.workspaces, self.path,
                                      document=None if self.path else self.document)
            # Only what the chosen scope writes to must still match: an Everywhere edit does not depend on which
            # session or project is open, so opening or saving a file never refuses it.
            keys = ('scope',) if everywhere else ('scope', 'workspace', 'workspaceIdentity') if type(expected) is dict and expected.get(
                'scope') == 'Workspace' else ('scope', 'workspace', 'session', 'workspaceIdentity')
            now = current.destination()
            if type(expected) is not dict or any(expected.get(key) != now[key] for key in keys):
                raise ValueError('The Settings destination changed. Refresh Settings and choose its scope again.')
            if require_available:
                current._require(expected['scope'])
        except (OSError, ValueError) as error:
            raise SettingsDestinationChanged(str(error)) from None
        return expected['scope']

    def _workspace_row(self):
        rows = [row for row in self.workspaces.read()['roots']
                if row.get('root_id', row.get('id')) == self.workspace]
        if len(rows) != 1:
            raise ValueError('Choose a registered workspace before editing its settings.')
        return rows[0]

    def _global_values(self):
        held = self.settings.read()
        keys = {id: held[key] for id, key in self.keys.items() if key in held}
        bindings = held.get('keybindings', {})
        if type(bindings) is dict:
            keys.update({'Keyboard.' + id: value for id, value in bindings.items()})
        return keys

    def maps(self):
        workspace = self._workspace_row().get('settings', {}) if self.workspace else {}
        session = ((self.document or {}).get('properties') or {}).get('settings', {})
        if type(workspace) is not dict or type(session) is not dict:
            raise ValueError('Saved scope settings must be a settings map.')
        return {'User': self._global_values(), 'Workspace': dict(workspace), 'Session': dict(session)}

    def selected(self):
        scope = self.settings.read().get('settingsScope', 'User')
        if scope not in self.SCOPES:
            raise ValueError('Choose Everywhere, Current workspace or Current session.')
        if scope == 'Workspace' and not self.workspace or scope == 'Session' and not self.document:
            return 'User'
        return scope

    def _require(self, scope):
        if scope not in self.SCOPES:
            raise ValueError('Choose a supported settings scope.')
        if scope == 'Workspace':
            row = self._workspace_row()
            if not Path(row.get('path', '')).is_dir():
                raise ValueError('The workspace folder is unavailable. Choose an available scope.')
        if scope == 'Session' and not self.document:
            raise ValueError('Open a session before editing session settings.')

    def _project(self, values):
        held = self.settings.read()
        for id, key in self.keys.items():
            held.pop(key, None)
            if id in values:
                held[key] = values[id]
        held['keybindings'] = {id.removeprefix('Keyboard.'): value for id, value in values.items() if id in self.keyboard}
        return _PreferenceValues(held)

    def effective(self, scope=None, maps=None):
        scope = scope or self.selected()
        values = {}
        maps = maps or self.maps()
        for name in self.SCOPES[:self.SCOPES.index(scope) + 1]:
            if name == 'Workspace' and scope == 'Session' and self.workspace:
                from .workspace_roots_catalogue import applied_workspace_settings
                values.update(applied_workspace_settings({**self._workspace_row(), 'settings': maps[name]}))
            else:
                values.update(maps[name])
        return values

    def read(self, scope=None):
        current = PreferenceScope(self.settings, self.workspaces, self.path,
                                  document=None if self.path else self.document)
        self.document, self.workspace, self.context_workspace = current.document, current.workspace, current.context_workspace
        scope = scope or getattr(self, 'view_scope', None) or self.selected()
        maps = self.maps()
        values = self._project(self.effective(scope, maps))
        keyboard = keyboard_settings(settings=self.settings if scope == 'User' else values)
        self.binding = self.destination()
        shown = self.binding['scope']
        notice = '' if self.selected() == shown else 'This scope is unavailable. Showing Everywhere values; choose an available scope before editing.'
        preferences = preference_settings(settings=values)
        # scopeOwned: this scope holds its own value (an override), so Reset shows and removes it to inherit the
        # parent's value, even when that own value equals the factory default.
        own = maps.get(scope, {})
        preferences['appearanceSettings'] = [{**row, 'scopeOwned': row['id'] in own} if row.get('id') in self.keys else row
                                             for row in preferences['appearanceSettings']]
        return {**preferences, **keyboard,
                'settingsScope': shown, 'settingsDestination': dict(self.binding), 'settingsScopeNotice': notice, 'activeWorkspace': self.settings.read().get('activeWorkspace', self.workspace),
                'settingsScopes': {'Workspace': bool(self.workspace), 'Session': bool(self.document)}}

    def validate(self, scope, values, maps):
        self._require(scope)
        if type(values) is not dict or len(values) > len(self.keys) + len(self.keyboard):
            raise ValueError('Import a supported settings map.')
        if any(id not in self.keys and id not in self.keyboard for id in values):
            raise ValueError('The import contains an unknown or nonportable setting.')
        projected = self._project(self.effective(scope, maps))
        for id, value in values.items():
            if id in self.keys:
                preference_settings('setAppearance', [id, value], projected)
        keyboard = keyboard_settings(settings=projected)
        if keyboard['keyboardError']:
            raise ValueError(keyboard['keyboardError'])

    def _write(self, scope, values, keyboard=True):
        self.assert_destination()
        if self.settings.read().get(RUN_MODE_LOCK_KEY) is True:
            current = self.maps()[scope]
            if current.get(RUN_MODE_ROW) != values.get(RUN_MODE_ROW):
                raise ValueError('The Everywhere approval mode is locked.')
        if scope == 'User':
            patch = {self.keys[id]: value for id, value in values.items() if id in self.keys}
            remove = [key for id, key in self.keys.items() if id not in values]
            previous = self.settings.read()
            width = self.keys['Appearance.Inspector width']
            if width in patch and patch[width] != previous.get(width) and 'inner' in previous.get('homeLayout', {}):
                layout = {key: value for key, value in previous['homeLayout'].items() if key != 'inner'}
                if layout:
                    patch['homeLayout'] = layout
                else:
                    remove.append('homeLayout')
            if keyboard:
                patch['keybindings'] = {id.removeprefix('Keyboard.'): value for id, value in values.items() if id in self.keyboard}
            self.settings.update(patch, remove=remove)
            follow_settings_to_account(self.settings.read())
        elif scope == 'Workspace':
            with self.workspaces.lock:
                held = self.workspaces.read()
                row = next(row for row in held['roots'] if row.get('root_id', row.get('id')) == self.workspace)
                row['settings'] = {**{id: value for id, value in row.get('settings', {}).items() if id not in self.keys and id not in self.keyboard}, **values}
                self.workspaces.write(held)
        else:
            from .session_files import set_session_fields
            old = ((self.document or {}).get('properties') or {}).get('settings', {})
            changes = {id: None for id in old if id in self.keys or id in self.keyboard}
            changes.update(values)
            from .canvas_documents import revision
            set_session_fields(self.path, {'settings': changes}, expected_revision=revision(self.document))
            from .session_files import read_document
            self.document = read_document(self.path)

    def change(self, changes, reset=False, keyboard=False):
        with self.settings.lock:
            scope = self.assert_destination()
            maps = self.maps()
            values = {} if reset else {id: value for id, value in maps[scope].items() if id in self.keys or id in self.keyboard}
            for id, value in changes.items():
                if value is None:
                    values.pop(id, None)
                else:
                    values[id] = value
            maps[scope] = values
            self.validate(scope, values, maps)
            held = self.settings.read()
            account_effects(held, changes, self.keys, self.settings)
            self._write(scope, values, keyboard=keyboard or reset or any(id in self.keyboard for id in changes))
        account_effects_after(self.settings.read(), changes, self.keys)
        return self.read()

    def select(self, scope, workspace='', expected=''):
        with self.settings.lock:
            self.assert_destination(require_available=False)
            if workspace:
                project = ((self.document or {}).get('properties') or {}).get('project')
                if self.document and project != workspace:
                    raise SettingsDestinationChanged('The session workspace changed. Refresh Settings and choose its scope again.')
                self.context_workspace = self.workspace = workspace
            self._require(scope)
            if expected and (self.document or {}).get('id') != expected:
                raise SettingsDestinationChanged('The session changed. Refresh Settings and retry.')
            self.settings.update({'settingsScope': scope, 'activeWorkspace': self.workspace})
        return self.read()

    def export(self, scope):
        if scope != 'All':
            self._require(scope)
        maps = self.maps()
        names = [name for name in self.SCOPES if name == 'User' or name == 'Workspace' and self.workspace or name == 'Session' and self.document] if scope == 'All' else [scope]
        return {'format': 'archhub.settings', 'version': 1, 'scopes': {
            name: {id: value for id, value in maps[name].items() if id in self.keys or id in self.keyboard} for name in names}}

    def import_values(self, payload):
        if (type(payload) is not dict or set(payload) != {'format', 'version', 'scopes'}
                or payload['format'] != 'archhub.settings' or type(payload['version']) is not int or payload['version'] != 1
                or type(payload['scopes']) is not dict or not payload['scopes'] or set(payload['scopes']) - set(self.SCOPES)):
            raise ValueError('Import an ArchHub settings export, version 1.')
        with self.settings.lock:
            destination = self.assert_destination()
            maps = self.maps()
            for scope, values in payload['scopes'].items():
                self.validate(scope, values, {**maps, scope: values})
            scope = destination
            if scope not in payload['scopes']:
                raise ValueError('This export has no values for the selected scope. Choose its scope before importing.')
            self._write(scope, payload['scopes'][scope])
        return self.read()


def validate_session_preferences(document, values):
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    folder = profile_directory() / 'settings'
    context = PreferenceScope(JsonFile(folder / 'settings.json', {}),
                              JsonFile(folder / 'workspaces.json', {'roots': []}), document=document)
    context.validate('Session', values, {**context.maps(), 'Session': values})




_SYNC_PATH = 'settings/preferences.json'
_PC_ONLY = ('Connections.Proxy', 'Connections.Work offline')  # the network is this PC's


def _synced_keys():
    rows = preference_settings(settings=_PreferenceValues({}))['appearanceSettings']
    return {row['storageKey'] for row in rows if row['page'] in ('Appearance', 'Connections') and row['id'] not in _PC_ONLY}


def _synced(held):
    """Look and Connections choices follow the account; Projects, Account and This PC stay on this PC."""
    return {key: held[key] for key in sorted(_synced_keys()) if key in held}


def _settings_file():
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    return JsonFile(profile_directory() / 'settings/settings.json', {})


def follow_settings_to_account(held):
    """Settings follow your account: a saved Everywhere value goes to the account (inert when signed out)."""
    if not held.get('syncSettings', True):
        return
    from . import account_sync
    content = account_sync.canonical(_synced(held))
    threading.Thread(target=account_sync.put, args=(_SYNC_PATH, content), name='settings-sync', daemon=True).start()


_WORKSPACES_PATH = 'settings/workspaces.json'
_ROOT_PC_FIELDS = ('available', 'identity')  # whether and which disk holds the folder is this PC's


def _workspaces_file():
    from .nograph_server import JsonFile
    from .session_files import profile_directory
    return JsonFile(profile_directory() / 'settings/workspaces.json', {'roots': []})


def _synced_roots(held):
    rows = [{k: v for k, v in row.items() if k not in _ROOT_PC_FIELDS} for row in held.get('roots', []) if isinstance(row, dict)]
    return {'roots': sorted(rows, key=lambda row: str(row.get('root_id')))}


def _sync_items():
    from . import account_sync
    held = _settings_file().read()
    if not held.get('syncSettings', True):
        return {}
    return {_SYNC_PATH: ({}, account_sync.canonical(_synced(held))),
            _WORKSPACES_PATH: ({}, account_sync.canonical(_synced_roots(_workspaces_file().read())))}


def _cache_workspaces(content):
    """The account's registered workspaces replace this PC's list; a folder this PC lacks shows unavailable."""
    store = _workspaces_file()
    with store.lock:
        held = store.read()
        local = {row.get('root_id'): row for row in held.get('roots', []) if isinstance(row, dict)}
        roots = []
        for row in json.loads(content).get('roots', []):
            kept = {k: v for k, v in local.get(row.get('root_id'), {}).items() if k == 'identity'}
            roots.append({**row, **kept, 'available': Path(str(row.get('path') or '')).is_dir()})
        store.write({**held, 'roots': roots})


def follow_settings_files():
    """A saved workspace change goes to the account (inert when signed out), from any process (the owner registers here)."""
    from . import account_sync
    register_settings_sync()
    threading.Thread(target=account_sync.pull_and_restore, args=('settings/',), name='settings-sync', daemon=True).start()


def _merge_workspaces(path, local, account):
    """First meeting with the account: its workspaces plus the ones only this PC had registered (by folder)."""
    if path != _WORKSPACES_PATH:
        return account
    theirs, mine = json.loads(account), json.loads(local)
    seen = {str(row.get('path') or '').casefold() for row in theirs.get('roots', [])}
    extra = [row for row in mine.get('roots', []) if str(row.get('path') or '').casefold() not in seen]
    if not extra:
        return account
    from . import account_sync
    return account_sync.canonical({**theirs, 'roots': sorted(theirs.get('roots', []) + extra,
                                                             key=lambda row: str(row.get('root_id')))})


def _sync_cache(path, content):
    settings = _settings_file()
    if not settings.read().get('syncSettings', True):
        return False
    if path == _WORKSPACES_PATH:
        _cache_workspaces(content)
        return True
    if path != _SYNC_PATH:
        return True
    rows = {row['storageKey']: row['id'] for row in preference_settings(settings=_PreferenceValues({}))['appearanceSettings']}
    admitted = {}
    for key, value in json.loads(content).items():
        if key in _synced_keys():
            try:  # the account's copy is checked like a local edit; a value this build refuses is skipped
                preference_settings('setAppearance', [rows[key], value], _PreferenceValues({}))
                admitted[key] = value
            except ValueError:
                continue
    settings.update(admitted)
    return True


def _policy_rows(held):
    """The office's values: every Projects row (standard, templates, CAD, naming, units), as this user holds them."""
    return [row for row in preference_settings(settings=_PreferenceValues(dict(held)))['appearanceSettings']
            if row['page'] == 'Projects']


def _active_office(cloud=None):
    rows = (cloud or cloud_call)('GET', '/v1/companies/mine').get('companies', [])
    office = next((row for row in rows if row.get('is_current')), None)
    if office is None:
        raise ValueError('Select your office in Account settings, then retry.')
    return office


def publish_office_policy(locked, held, cloud=None):
    """Office policy row, admin side: the office's lock and this admin's Projects values go to the cloud."""
    office = _active_office(cloud)
    if office.get('role') not in ('owner', 'admin'):
        raise ValueError('Only an office owner or admin can change the office policy.')
    values = {row['storageKey']: row['value'] for row in _policy_rows(held)}
    from .hook_decision import RUN_MODE_KEY
    endpoint = '/v1/companies/{company_id}/policy'.format(company_id=quote(office['id'], safe=''))
    current = (cloud or cloud_call)('GET', endpoint).get('values') or {}
    values.update({key: current[key] for key in (RUN_MODE_KEY, RUN_MODE_LOCK_KEY) if key in current})
    answer = (cloud or cloud_call)('PUT', endpoint,
                                   {'locked': bool(locked), 'values': values})
    return {'locked': bool(answer.get('locked')), 'admin': True, 'keys': sorted(values), 'office': office['id']}


def apply_office_policy(policy, role, settings):
    """Office policy row, every member: the office's lock state, and while locked its values replace this PC's."""
    admin = role in ('owner', 'admin')
    locked = bool(policy.get('locked'))
    values = policy.get('values') if isinstance(policy.get('values'), dict) else {}
    patch = {'policyLock': OFFICE_LOCKED if locked else OFFICE_OPEN,
             'officePolicy': {'locked': locked, 'admin': admin, 'keys': sorted(values), 'office': policy.get('company_id', '')}}
    from .hook_decision import RUN_MODE_KEY, run_mode_name
    patch[RUN_MODE_LOCK_KEY] = values.get(RUN_MODE_LOCK_KEY) is True
    mode = run_mode_name(values.get(RUN_MODE_KEY))
    if patch[RUN_MODE_LOCK_KEY] and mode:
        patch[RUN_MODE_KEY] = mode
    if locked and not admin:
        ids = {row['storageKey']: row['id'] for row in _policy_rows(settings.read())}
        for key, value in values.items():
            try:  # the office's value is checked like a local edit; one this build refuses is skipped
                preference_settings('setAppearance', [ids[key], value], _PreferenceValues({}))
                patch[key] = value
            except (KeyError, ValueError):
                continue
    settings.update(patch)
    return patch['officePolicy']


def account_effects(held, changes, keys, settings):
    """Rows whose value acts outside settings.json run first, so a refusal stores nothing."""
    policy = held.get('officePolicy') or {}
    if policy.get('locked') and not policy.get('admin'):
        named = [id for id in changes if keys.get(id) in set(policy.get('keys') or ())]
        if named:
            raise ValueError(named[0].split('.', 1)[-1] + ' is locked by your office admin (Settings › Account › Office policy).')
    if 'Account.Office policy' in changes:
        choice = changes['Account.Office policy'] or OFFICE_OPEN
        if choice != held.get('policyLock', OFFICE_OPEN):
            settings.update({'officePolicy': publish_office_policy(choice == OFFICE_LOCKED, held)})
    office_changed = 'Account.Office server folder' in changes
    if 'Account.Sync .archhub files' in changes or office_changed:
        from .session_files import apply_files_sync
        previous = held.get('syncFiles', 'ArchHub account')
        choice = (changes.get('Account.Sync .archhub files') if 'Account.Sync .archhub files' in changes else previous) or 'Off'
        office = (changes['Account.Office server folder'] if office_changed else held.get('officeServer')) or ''
        if choice != previous or (office_changed and choice == 'Office server'):  # a new office folder moves it again
            apply_files_sync(previous, choice, office)
    if changes.get('Account.Access ends') == 'When the project ends' and not active_project_end():
        raise ValueError('Access ends: set the project end date in this row first.')


def account_effects_after(held, changes, keys):
    if changes.get('Account.Brain follows your account') is True:
        from . import brain_files
        brain_files.sync_in_background(force=True)
    policy = held.get('officePolicy') or {}
    if policy.get('locked') and policy.get('admin') and any(keys.get(id) in set(policy.get('keys') or ()) for id in changes):
        publish_office_policy(True, held)  # the admin's own edit is the office's new value


def register_settings_sync():
    """The settings/ namespace of the account-sync owner (idempotent), next to connections/."""
    from . import account_sync
    account_sync.register('settings/', items=_sync_items, cache=_sync_cache, drop=lambda path, meta: None,
                          conflict_copies=False, merge=_merge_workspaces)


def preference_scope(document=None):
    from .nograph_server import JsonFile
    from .session_files import SessionFiles, profile_directory
    folder = profile_directory() / 'settings'
    return PreferenceScope(JsonFile(folder / 'settings.json', {}),
                           JsonFile(folder / 'workspaces.json', {'roots': []}),
                           path=SessionFiles().current_path() if document is None else '', document=document)


def agent_reply_language(document=None, session_choice="Account default", fallback="English"):
    """The reply language of a conversation: the session's own choice (its Session node's Reply in) overrides the
    account default (Settings > Account > Agents reply in, through its scopes); 'Account default' inherits it."""
    if session_choice in ("English", "Arabic", "Both"):
        return session_choice
    scope = preference_scope(document)
    level = "Session" if scope.document else "Workspace" if scope.workspace else "User"
    language = scope.effective(level).get("Account.Agents reply in", fallback)
    return language if language in ("English", "Arabic", "Both") else fallback


def people_reply_instruction(*, founder=False):
    """External conversations follow their recipient unless the account explicitly overrides it."""
    language = agent_reply_language(fallback="")
    if language:
        return reply_instruction(language)
    return ("Reply in Egyptian Arabic, starting with 🤖; laugh only with 😅😂." if founder else
            "Reply in the language of the message being answered; use English when unclear.")


def reply_instruction(language):
    return "Write the user-facing reply in both English and Arabic." if language == "Both" else f"Write the user-facing reply in {language}."


def write_preference(document, identity, value):
    owner = preference_scope(document)
    if owner.assert_destination() != 'Session' or document is None:
        return owner.change({identity: value})
    props = document.setdefault('properties', {})
    values = {**props.get('settings', {}), identity: value}
    owner.validate('Session', values, {**owner.maps(), 'Session': values})
    owner.assert_destination()
    props['settings'] = values
    return owner.read()
