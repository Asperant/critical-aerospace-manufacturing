#!/usr/bin/python3 -I
"""Profile-bound GitHub authentication. No persistent credential copying."""

import os
import pwd
import resource
import stat
import subprocess
import sys
from pathlib import Path

IDENTITIES = {
    "asrin": "Asperant",
    "selman": "selorito",
    "batuhan": "Ejlonn",
    "yavuz": "Yavuzgmus",
}
PROFILES = Path("/srv/ailab/user-profiles")
WORKSPACES = Path("/srv/ailab/workspaces")
GH = "/usr/bin/gh"
GIT = "/usr/bin/git"
INSTALLED = "/usr/local/libexec/cap-github.py"
# Explicit invalid transport: no desktop bus, autolaunch or shared keyring access.
NO_KEYRING = "unix:path=/dev/null/cap-github-no-keyring"


class Failure(Exception):
    pass


def select(explicit=None, inherited=None, cwd=None):
    env = os.environ if inherited is None else inherited
    cwd = Path.cwd().resolve() if cwd is None else Path(cwd).resolve()
    location = None
    for person in IDENTITIES:
        if cwd.is_relative_to((WORKSPACES / person / "project").resolve()):
            location = person
    selected = explicit or env.get("CAP_PROFILE") or location
    if selected not in IDENTITIES:
        raise Failure(
            "Select a developer with cap-github --profile PERSON, or use its workspace."
        )
    if location and location != selected:
        raise Failure(
            "Workspace and selected developer disagree; authentication refused."
        )
    return selected


def environment(person, inherited=None):
    env = dict(os.environ if inherited is None else inherited)
    for key in list(env):
        if key.startswith(
            (
                "GH_",
                "GITHUB_",
                "GIT_CONFIG_",
                "GIT_TRACE",
                "GIT_CURL_",
                "VSCODE_GIT_ASKPASS",
            )
        ) or key in {
            "DEBUG",
            "GIT_ASKPASS",
            "SSH_ASKPASS",
            "GIT_TRACE",
            "GIT_CONFIG",
            "GIT_CONFIG_PARAMETERS",
            "GIT_PROXY_COMMAND",
            "LD_PRELOAD",
            "LD_LIBRARY_PATH",
        }:
            env.pop(key, None)
    env.update(
        CAP_PROFILE=person,
        GH_CONFIG_DIR=str(PROFILES / person / "gh"),
        GH_HOST="github.com",
        GH_PROMPT_DISABLED="1",
        GH_NO_UPDATE_NOTIFIER="1",
        DBUS_SESSION_BUS_ADDRESS=NO_KEYRING,
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ASKPASS="/bin/false",
        SSH_ASKPASS="/bin/false",
    )
    return env


def config_value(env, key):
    result = subprocess.run(
        [GH, "config", "get", key, "--host", "github.com"],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode:
        raise Failure(
            "Profile credential configuration is missing or unusable; no fallback attempted."
        )
    return result.stdout.strip()


def credential(person):
    env = environment(person)
    directory = Path(env["GH_CONFIG_DIR"])
    hosts = directory / "hosts.yml"
    for path, mode in [(directory, 0o700), (hosts, 0o600)]:
        try:
            info = path.lstat()
        except OSError:
            raise Failure(
                f"{person}: individual file-store login required; no fallback attempted."
            ) from None
        if (
            stat.S_ISLNK(info.st_mode)
            or info.st_uid != pwd.getpwnam(person).pw_uid
            or stat.S_IMODE(info.st_mode) != mode
            or (path == directory and not stat.S_ISDIR(info.st_mode))
            or (path == hosts and not stat.S_ISREG(info.st_mode))
        ):
            raise Failure(
                "Credential path ownership/type/mode is invalid; authentication refused."
            )
    if config_value(env, "user").lower() != IDENTITIES[person].lower():
        raise Failure("Configured GitHub account differs from the selected developer.")
    # Native CLI parsing; even a missing oauth_token cannot reach a real keyring.
    token = config_value(env, "oauth_token")
    if not token or any(c.isspace() for c in token):
        raise Failure(
            "Profile credential is missing or malformed; authentication refused."
        )
    return env, token


def verify(person, env, token):
    bound = dict(env, GH_TOKEN=token)
    result = subprocess.run(
        [GH, "api", "--hostname", "github.com", "user", "--jq", ".login"],
        env=bound,
        capture_output=True,
        text=True,
        timeout=25,
    )
    if result.returncode or result.stdout.strip().lower() != IDENTITIES[person].lower():
        raise Failure(
            "Actual GitHub API identity is unavailable or mismatched; authentication refused."
        )
    return bound


def bound_environment(person):
    env, token = credential(person)
    return verify(person, env, token)


def gh_command(person, args):
    # Compatibility with the unchanged repository helper !gh auth git-credential.
    if args[:2] == ["auth", "git-credential"] and len(args) == 3:
        return helper(person, args[2])
    if (
        args[:1] == ["auth"]
        or args[:1] == ["config"]
        or "--show-token" in args
        or "--hostname" in args
        or "-h" in args
    ):
        raise Failure(
            "Use cap-github verify or the separately authorized login procedure; auth/config overrides disabled."
        )
    env = bound_environment(person)
    # The verified token is pinned for the command; no subsequent active-slot lookup.
    return subprocess.run([GH, *args], env=env).returncode


def helper(person, operation, stream=None, output=None):
    stream = sys.stdin if stream is None else stream
    output = sys.stdout if output is None else output
    if operation in {"store", "erase"}:
        # Never mutate either credential store as a side effect of Git.
        return 0
    if operation != "get":
        raise Failure("Unsupported credential operation.")
    request = stream.read(65537)
    fields = {}
    for line in request.splitlines():
        if not line:
            break
        key, sep, value = line.partition("=")
        if not sep or key in fields:
            output.write("quit=true\n\n")
            return 1
        fields[key] = value
    if (
        len(request) > 65536
        or fields.get("protocol") != "https"
        or fields.get("host") != "github.com"
        or fields.get("username", IDENTITIES[person]).lower()
        != IDENTITIES[person].lower()
        or "password" in fields
    ):
        output.write("quit=true\n\n")
        return 1
    try:
        env = bound_environment(person)
    except (Failure, OSError, subprocess.SubprocessError):
        output.write("quit=true\n\n")
        raise
    # Credential protocol stdout is only for Git, never a diagnostic/report sink.
    output.write(
        "username=" + IDENTITIES[person] + "\npassword=" + env["GH_TOKEN"] + "\n\n"
    )
    return 0


def git_command(person, args):
    env = environment(person)
    # Highest-priority command configuration clears local/system helper chains.
    helper_cmd = f"!/usr/bin/python3 -I {INSTALLED} --profile {person} helper"
    command = [
        GIT,
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=" + helper_cmd,
        "-c",
        "credential.interactive=false",
        "-c",
        "core.askPass=/bin/false",
        "-c",
        "http.extraHeader=",
        *args,
    ]
    return subprocess.run(command, env=env).returncode


def login(person):
    # This entrypoint must only be invoked by the developer after explicit authorization.
    directory = PROFILES / person / "gh"
    if directory.exists():
        raise Failure(
            "File store already exists; explicit recovery authorization required. Nothing replaced."
        )
    directory.mkdir(mode=0o700)
    env = environment(person)
    env.pop("GH_PROMPT_DISABLED", None)
    env["GH_BROWSER"] = "/bin/false"
    # Disconnecting D-Bus also prevents gh 2.46 activateUser from deleting/updating
    # the existing shared keyring active slot, even with --insecure-storage.
    result = subprocess.run(
        [
            GH,
            "auth",
            "login",
            "--hostname",
            "github.com",
            "--git-protocol",
            "https",
            "--web",
            "--insecure-storage",
        ],
        env=env,
    )
    if result.returncode:
        raise Failure(
            "Login incomplete; existing credentials preserved. Recovery requires explicit authorization."
        )
    hosts = directory / "hosts.yml"
    if hosts.is_symlink() or not hosts.is_file():
        raise Failure("Login did not produce the expected credential file.")
    hosts.chmod(0o600)
    bound_environment(person)
    print(person + ": verified " + IDENTITIES[person])
    return 0


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    args = sys.argv[1:]
    invoked = Path(sys.argv[0]).name
    explicit = None
    if args[:1] == ["--profile"]:
        if len(args) < 2:
            raise Failure("Missing developer name.")
        explicit, args = args[1], args[2:]
    if invoked in {"gh", "git"}:
        action = invoked
    elif args:
        action, args = args[0], args[1:]
    else:
        raise Failure("Usage: cap-github --profile PERSON {verify|gh|git|helper|login}")
    try:
        person = select(explicit)
    except Failure:
        if (action == "helper" and args == ["get"]) or (
            action == "gh" and args == ["auth", "git-credential", "get"]
        ):
            print("quit=true\n")
        raise
    if action == "verify" and not args:
        bound_environment(person)
        print(person + ": verified " + IDENTITIES[person])
        return 0
    if action == "gh":
        return gh_command(person, args)
    if action == "git":
        return git_command(person, args)
    if action == "helper" and len(args) == 1:
        return helper(person, args[0])
    if action == "login" and not args:
        return login(person)
    raise Failure("Unsupported command.")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (Failure, OSError, subprocess.SubprocessError) as exc:
        # Never include subprocess output/arguments/environment in diagnostics.
        message = (
            str(exc)
            if isinstance(exc, Failure)
            else "Operation failed; sensitive diagnostics suppressed."
        )
        print("cap-github: " + message, file=sys.stderr)
        raise SystemExit(78) from exc
