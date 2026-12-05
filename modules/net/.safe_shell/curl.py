# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HTTP transfers for SafeShell. The worker plans a transfer; only the host performs I/O."""
import math
import re
from dataclasses import asdict, dataclass, field, replace
from urllib.parse import quote, urljoin, urlsplit

from safeshell.channel import DEFAULT_MAX_BLOCK
from safeshell.declaration import Flag, command, host, main
from safeshell.flags import Written

METHODS = frozenset(('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'))
REDIRECTS = frozenset((301, 302, 303, 307, 308))
MAX_REDIRECTS = 50
FIELDS = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
FORMATS = {'http_code', 'response_code', 'url_effective'}
BODY_OPTIONS = {'data', 'data_raw', 'data_binary', 'data_urlencode', 'json'}


class CurlError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def option(param, forms, description, takes_value=False):
    return Flag(*forms.split(), param=param, takes_value=takes_value, repeatable=True,
                description=description)


FLAGS = (
    option('next', '--next', 'Begin another option group. This profile executes one transfer.'),
    option('silent', '-s --silent', 'Suppress progress and error text.'),
    option('show_error', '-S --show-error', 'Show errors even in silent mode.'),
    option('fail', '-f --fail', 'Fail on HTTP errors.'),
    option('follow', '-L --location', 'Follow HTTP and HTTPS redirects.'),
    option('output', '-o --output', 'Write body to FILE, - for stdout.', True),
    option('remote_name', '-O --remote-name', 'Save using the name from the URL.'),
    option('user_agent', '-A --user-agent', 'Set the User-Agent header.', True),
    option('head', '-I --head', 'Fetch and display response headers.'),
    option('include', '-i --show-headers --include', 'Include response headers in output.'),
    option('dump', '-D --dump-header', 'Write response headers to FILE or -.', True),
    option('report', '-w --write-out', 'Format the status code or effective URL.', True),
    option('header', '-H --header', 'Set a request header.', True),
    option('get', '-G --get', 'Put request data in the URL query.'),
    option('request', '-X --request', 'Set the HTTP method.', True),
    option('data', '-d --data --data-ascii', 'Send form data or @file.', True),
    option('data_raw', '--data-raw', 'Send literal form data.', True),
    option('data_binary', '--data-binary', 'Send bytes, @file, or @-.', True),
    option('data_urlencode', '--data-urlencode', 'URL-encode text or the value in name=value.', True),
    option('json', '--json', 'Send JSON text or @file.', True),
    option('connect', '--connect-timeout', 'Limit connection time in seconds.', True),
    option('total', '-m --max-time', 'Limit total transfer time in seconds.', True),
)


def http_url(value):
    try:
        parts = urlsplit(value)
        port = parts.port
        if parts.scheme and parts.scheme not in ('http', 'https'):
            raise CurlError(1, 'Only HTTP and HTTPS URLs are supported.')
        if not parts.scheme or not parts.hostname or parts.username is not None or port == 0:
            raise ValueError()
        if any(ord(c) < 33 or ord(c) == 127 for c in value) or '\\' in parts.netloc:
            raise ValueError()
        parts.netloc.encode('ascii')
        parts.path.encode('ascii')
        parts.query.encode('ascii')
    except (ValueError, UnicodeError):
        raise CurlError(3, 'Expected an HTTP(S) URL with a host and escaped path.') from None
    return parts._replace(path=parts.path or '/').geturl()


def origin(url):
    p = urlsplit(url)
    return p.scheme, p.hostname, p.port or (443 if p.scheme == 'https' else 80)


def seconds(value):
    try:
        n = float(value)
        if not math.isfinite(n) or n < 0:
            raise ValueError()
    except ValueError:
        raise CurlError(2, 'Timeout must be a non-negative number of seconds.') from None
    return n or None


def report_parts(text):
    """Compile the supported write-out language before any external action."""
    parts = []
    at = 0
    for m in re.finditer(r'%\{([^}]*)\}|%%|%\{|\\[nrt\\]', text):
        parts.append((False, text[at:m.start()]))
        token = m[0]
        if token.startswith('%{'):
            if m[1] not in FORMATS:
                raise CurlError(2, 'Unsupported --write-out variable: ' + token)
            parts.append((True, m[1]))
        else:
            parts.append((False, {'%%': '%', r'\n': '\n', r'\r': '\r',
                                  r'\t': '\t', '\\\\': '\\'}[token]))
        at = m.end()
    parts.append((False, text[at:]))
    return parts


def header_pair(value):
    name, sep, contents = value.partition(':')
    if not sep or not contents.strip() or not FIELDS.fullmatch(name):
        raise CurlError(2, 'Use -H "Name: value". Empty and suppressed fields are unsupported.')
    if any(ord(c) < 32 and c != '\t' or ord(c) == 127 or ord(c) > 255 for c in contents):
        raise CurlError(2, 'Invalid HTTP header value.')
    if name.lower() in {'host', 'proxy-authorization', 'connection', 'transfer-encoding', 'content-length'}:
        raise CurlError(2, 'The transport manages the ' + name + ' header.')
    return name, contents.strip()


@dataclass(slots=True)
class Transfer:
    url: str = ''
    user_agent: str = None
    headers: dict = field(default_factory=dict)
    data: list = field(default_factory=list)
    head: bool = False
    get: bool = False
    include: bool = False
    follow: bool = False
    fail: bool = False
    silent: bool = False
    show_error: bool = False
    request: str = ''
    output: str = '-'
    dump: str = ''
    report: list = field(default_factory=list)
    connect: float = None
    total: float = None


@dataclass(slots=True)
class Operation:
    defaults: Transfer = field(default_factory=Transfer)
    urls: list = field(default_factory=list)
    outputs: list = field(default_factory=list)

    def bind(self, resolve):
        if not self.urls:
            raise CurlError(2, 'Supply an HTTP or HTTPS URL for each group.')
        if len(self.outputs) > len(self.urls):
            raise CurlError(2, 'More output destinations than URLs.')
        jobs = []
        for index, url in enumerate(self.urls):
            output = self.outputs[index] if index < len(self.outputs) else '-'
            if output is None:
                output = urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1] or 'curl_response'
                if output in ('.', '..', '-') or any(c in output for c in '\\:'):
                    raise CurlError(23, 'Remote filename is unsuitable. Choose an explicit -o filename.')
            if output not in ('-', '/dev/null'):
                output = resolve(output)
            jobs.append(replace(self.defaults, url=url, output=output, headers=dict(self.defaults.headers)))
        return jobs


@dataclass(slots=True)
class Invocation:
    groups: list

    def single(self):
        if len(self.groups) != 1 or len(self.groups[0]) != 1:
            raise CurlError(2, 'This profile executes one transfer. Use a separate curl command for each URL.')
        return self.groups[0][0]


def plan(words, resolve):
    operation = Operation()
    groups = [operation]
    silent = show_error = False
    ordered = iter(words)
    for word in ordered:
        if word.kind == Written.PLAIN:
            url = http_url(word.text)
            parts = urlsplit(url)
            if any(c in parts.path + parts.query for c in '{}[]'):
                raise CurlError(3, 'URL globbing is unsupported. Percent-encode literal braces and brackets.')
            operation.urls.append(url)
            continue
        key = word.param
        job = operation.defaults
        if key == 'next':
            operation = Operation()
            groups.append(operation)
        elif key == 'silent':
            silent = True
        elif key == 'show_error':
            show_error = True
        elif key in BODY_OPTIONS:
            value = next(ordered).text
            if key == 'data_urlencode' and '@' in value and '=' not in value:
                raise CurlError(2, '--data-urlencode supports text or name=value in this profile.')
            job.data.append((key, value))
        elif key in ('output', 'remote_name'):
            output = None if key == 'remote_name' else next(ordered).text
            if output == '':
                raise CurlError(2, 'Missing output filename.')
            operation.outputs.append(output)
        elif key == 'header':
            name, value = header_pair(next(ordered).text)
            if name.lower() in job.headers:
                raise CurlError(2, 'Repeated request header is unsupported: ' + name)
            job.headers[name.lower()] = value
        elif key == 'user_agent':
            job.user_agent = next(ordered).text
        elif key in ('connect', 'total'):
            setattr(job, key, seconds(next(ordered).text))
        elif key in ('dump', 'request'):
            value = next(ordered).text
            if not value:
                raise CurlError(2, 'Missing value for ' + word.text)
            setattr(job, key, value)
        elif key == 'report':
            job.report = report_parts(next(ordered).text)
        else:
            setattr(job, key, True)
    bound = []
    for group in groups:
        job = group.defaults
        job.silent, job.show_error = silent, show_error
        if job.request and job.request not in METHODS:
            raise CurlError(2, 'Supported methods: ' + ', '.join(sorted(METHODS)))
        if job.head and job.data and not job.get:
            raise CurlError(2, 'Use -G to combine query data with -I.')
        if job.user_agent is not None and 'user-agent' not in job.headers:
            job.headers['user-agent'] = header_pair('User-Agent:' + job.user_agent)[1]
        if job.dump and job.dump not in ('-', '/dev/null'):
            job.dump = resolve(job.dump)
        bound.append(group.bind(resolve))
    return Invocation(bound)


def add_limited(buf, data, limit):
    if len(data) > limit - len(buf):
        raise CurlError(63, f'curl transfer exceeds the configured {limit}-byte buffer.')
    buf.extend(data)


def payload(job, stdin, files, limit):
    body = bytearray()
    has_json = any(key == 'json' for key, _ in job.data)
    if has_json and any(key != 'json' for key, _ in job.data):
        raise CurlError(2, 'Use one data encoding per transfer when sending JSON.')
    for index, (key, value) in enumerate(job.data):
        if key == 'data_urlencode':
            name, sep, text = value.partition('=')
            prefix = name + '=' if name and sep else ''
            raw = (prefix + quote(text if sep else value, safe='')).encode()
        elif key != 'data_raw' and value.startswith('@'):
            if value == '@-':
                raw, stdin = stdin, b''
            else:
                try:
                    raw = files.read(value[1:], 0, limit + 1)
                except OSError as err:
                    raise CurlError(26, 'Could not read the requested data file.') from err
            if len(raw) > limit:
                raise CurlError(63, 'Input data exceeds the curl buffer limit.')
            if key == 'data':
                raw = raw.replace(b'\r', b'').replace(b'\n', b'').replace(b'\0', b'')
        else:
            raw = value.encode()
        if index and not has_json:
            add_limited(body, b'&', limit)
        add_limited(body, raw, limit)
    if has_json:
        job.headers.setdefault('content-type', 'application/json')
        job.headers.setdefault('accept', 'application/json')
    elif job.data and not job.get:
        job.headers.setdefault('content-type', 'application/x-www-form-urlencoded')
    job.headers.setdefault('accept', '*/*')
    job.headers.setdefault('user-agent', 'curl/SafeShell')
    if job.get and body:
        try:
            query = body.decode('ascii')
        except UnicodeDecodeError:
            raise CurlError(3, 'Use --data-urlencode for non-ASCII query data.') from None
        parts = urlsplit(job.url)
        combined = parts.query + '&' + query if parts.query else query
        job.url = http_url(parts._replace(query=combined).geturl())
        return b''
    return bytes(body)


def error_message(code, detail, job):
    return {'code': code, 'error': '' if job.silent and not job.show_error else f'curl: ({code}) {detail}\n',
            'stdout': b''}


def network_error(err):
    if isinstance(err, TimeoutError):
        return CurlError(28, 'Operation timed out.')
    categories = {
        'certificate': (60, 'TLS certificate verification failed.'),
        'tls': (35, 'TLS handshake failed.'),
        'dns': (6, 'Could not resolve the host.'),
        'size': (63, 'Response exceeds the configured network limit.'),
    }
    category = getattr(err, 'net_http_failure', None)
    if category in categories:
        return CurlError(*categories[category])
    if isinstance(err, ConnectionRefusedError):
        return CurlError(7, 'Could not connect to the host.')
    return CurlError(56, 'Failure receiving network data.')


@dataclass(slots=True)
class Observations:
    url: str
    status: int = 0

    def append_report(self, stdout, fmt, limit):
        code = f'{self.status:03d}'
        values = {'http_code': code, 'response_code': code, 'url_effective': self.url}
        for variable, value in fmt:
            text = values[value] if variable else value
            add_limited(stdout, text.encode(), limit)


async def receive(system, job, read_input, limit, observed):
    """Drive one HTTP transfer. Each redirect has its own owned exchange."""
    module = system.module
    body = read_input()
    url = http_url(job.url)
    method = 'HEAD' if job.head else 'POST' if job.data and not job.get else 'GET'
    headers = dict(job.headers)
    echoed = bytearray()
    content = bytearray()
    need_heads = bool(job.head or job.include or job.dump)
    clock = module.kernel_get_act_atomic('sys.time.monotonic') if job.total or job.connect else None
    deadline = clock.run().value + job.total if job.total else None
    for redirects in range(MAX_REDIRECTS + 1):
        observed.url = url
        connect_deadline = clock.run().value + job.connect if job.connect else None
        opener = module.kernel_get_act_atomic('net.http_client.stream.begin')
        begin = (await opener.run_async(job.request or method, url, headers, body,
                                        None, job.connect, None, 'stdlib', need_heads, deadline, connect_deadline)).value
        talon = begin['talon']
        try:
            status = observed.status = begin['status']
            if need_heads:
                add_limited(echoed, begin['head_bytes'], limit)
            location = begin['headers'].get('location')
            if job.follow and status in REDIRECTS and location:
                if redirects == MAX_REDIRECTS:
                    raise CurlError(47, 'Too many redirects.')
                target = http_url(urljoin(url, location))
                if (status in (301, 302) and method == 'POST') or (status == 303 and method != 'HEAD'):
                    method, body = 'GET', b''
                    headers.pop('content-type', None)
                if origin(target) != origin(url):
                    headers.pop('authorization', None)
                    headers.pop('cookie', None)
                    if body:
                        raise CurlError(2, 'Sending a request body to a different redirect origin is disabled.')
                url = target
                continue
            if not (job.fail and status >= 400) and not job.head:
                reader = module.kernel_get_act_atomic('net.http_client.stream.next')
                received = 0
                while True:
                    piece = (await reader.run_async(talon)).value
                    received += len(piece['data'])
                    if received + len(echoed) > limit:
                        raise CurlError(63, f'Response exceeds the configured {limit}-byte buffer.')
                    if job.output != '/dev/null':
                        content.extend(piece['data'])
                    if piece['done']:
                        break
            return echoed, content
        finally:
            await module.kernel_get_act_atomic('net.http_client.stream.finish').run_async(talon)


def finish(system, job, observed, heads, content, limit):
    status = observed.status
    stdout = bytearray()
    outputs = []
    failed = job.fail and status >= 400
    if job.dump:
        outputs.append((job.dump, heads))
    if not failed and job.output != '/dev/null':
        if job.include or job.head:
            content = heads + content
        outputs.append((job.output, content))

    # Assemble and check all local output sizes before the first file write.
    for target, data in outputs:
        if target == '-':
            add_limited(stdout, data, limit)
    observed.append_report(stdout, job.report, limit)
    for target, data in outputs:
        if target not in ('-', '/dev/null'):
            system.files.write(target, bytes(data))
    result = (error_message(22, f'The requested URL returned HTTP {status}.', job)
              if failed else {'code': 0, 'error': ''})
    result['stdout'] = bytes(stdout)
    return result


def buffer_limit(settings):
    limits = settings['limits']
    configured = min(limits['curl_buffer_mb'], limits['max_body_mb']) * 1024 * 1024
    # Leave room for the enclosing 078 message and command metadata.
    return min(configured, DEFAULT_MAX_BLOCK // 2)


def check_destinations(system, job):
    targets = [p for p in (job.output, job.dump) if p not in ('', '-', '/dev/null')]
    for target in targets:
        system.files.check_write(target)
    if len(targets) < 2:
        return
    module = system.module
    keys = []
    if not module.kernel_module_exists_atomic('files'):
        raise CurlError(23, 'Checking two output files requires the Files module.')
    public = {fn.name for fn in module.kernel_get_module_public_functions_atomic('files')}
    if not {'canonize_path', 'write_path_key'} <= public:
        raise CurlError(23, 'Files cannot verify two output destinations on this host.')
    for path in targets:
        try:
            canonical = module.kernel_call_module_function_non_atomic('files', 'canonize_path', path, path)
            key = module.kernel_call_module_function_non_atomic('files', 'write_path_key', canonical)
        except ValueError as err:
            raise CurlError(23, 'Cannot verify the output filename. Choose a different path.') from err
        system.files.check_write(canonical, single_name=True)
        keys.append(key)
    if keys[0] == keys[1]:
        raise CurlError(23, 'Use distinct files for the response body and headers.')


async def execute_transfer(system, job, read_input, limit, observed, driver=receive):
    """Run one driver with its source and destinations scoped to this invocation."""
    destinations = (job.output, job.dump)
    check_destinations(system, job)
    operation = driver(system, job, read_input, limit, observed)
    try:
        outcome = await system.wait_for(operation, job.total) if job.total else await operation
    except OSError as err:
        raise network_error(err) from err
    if destinations != (job.output, job.dump):
        check_destinations(system, job)
    return finish(system, job, observed, *outcome, limit)


@command('curl', flags=FLAGS, description='Transfer one HTTP(S) URL. Use -o FILE for binary output, '
         '-I for headers, or --json DATA for an API request.',
         differences='HTTP(S), one URL, bounded bodies, and the listed options. TLS uses the system trust store. '
                     'Cross-origin redirects cannot forward a request body. No terminal progress meter.',
         result_codes=(0, 1, 2, 3, 6, 7, 22, 23, 26, 28, 35, 47, 56, 60, 63))
class Curl:
    @main
    async def run(self, ctx, *urls, **options):
        try:
            job = plan(ctx.written, ctx.resolve).single()
        except CurlError as error:
            ctx.write_error(f'curl: ({error.code}) {error}\n')
            return error.code
        needs_stdin = any(key not in ('data_raw', 'data_urlencode') and v == '@-' for key, v in job.data)
        if needs_stdin:
            from provider_settings import get
            if len(ctx.input.data) > buffer_limit(get('net')):
                result = error_message(63, 'Input data exceeds the curl buffer limit.', job)
                if result['error']:
                    ctx.write_error(result['error'])
                return result['code']
        reply = await ctx.channel.call('transfer', {'job': asdict(job), 'stdin': ctx.input.data if needs_stdin else b''})
        ctx.write(reply['stdout'])
        if reply['error']:
            ctx.write_error(reply['error'])
        return reply['code']

    @host('transfer', system=True)
    async def transfer(self, system, request):
        job = Transfer(**request['job'])
        settings = (await system.module.kernel_read_settings_async('net')).values()
        limit = buffer_limit(settings)
        observed = Observations(job.url)
        try:
            job.url = http_url(job.url)
            if job.request and job.request not in METHODS:
                raise CurlError(2, 'Unsupported HTTP method.')
            def read_input():
                return payload(job, request['stdin'], system.files, limit)

            client = settings['client']
            if job.connect and client['connect_timeout_sec']:
                job.connect = min(job.connect, client['connect_timeout_sec'])
            observed.url = job.url
            return await execute_transfer(system, job, read_input, limit, observed)
        except ValueError:
            result = error_message(3, 'Invalid HTTP request parameters.', job)
        except CurlError as err:
            result = error_message(err.code, str(err), job)
        except OSError:
            result = error_message(23, 'Could not write the requested output file. Check its path and access mode.', job)
        report = bytearray()
        try:
            observed.append_report(report, job.report, limit)
        except CurlError as error:
            return error_message(error.code, str(error), job)
        result['stdout'] = bytes(report)
        return result
