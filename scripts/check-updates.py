#!/usr/bin/env python3
"""Weekly check for new versions of your Docker apps and for Pi system updates.

It doesn't download anything: it asks the registry whether a newer version exists. It never
restarts or recreates a running app, since several of them hold your data. Results go to Homebase, which shows them on the System screen and
sends one notification when something new turns up.

Install (Sundays at 10:17):
  (crontab -l 2>/dev/null; echo "17 10 * * 0 python3 $HOME/homebase/scripts/check-updates.py") | crontab -

Settings (environment, e.g. in the crontab line): HOMEBASE_CONTAINER=homebase
"""
import datetime as dt
import json
import os
import subprocess

HOMEBASE = os.getenv("HOMEBASE_CONTAINER", "homebase")
SKIP_IMAGES = ("python:",)  # Homebase's own base image: harmless and noisy


def run(*cmd, timeout=600):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, ""
    return r.returncode, r.stdout.strip()


def containers():
    code, out = run("docker", "ps", "--format", "{{.Names}}")
    if code:
        return []
    names = [n for n in out.splitlines() if n]
    if not names:
        return []
    code, out = run("docker", "inspect", *names)
    return json.loads(out) if not code else []


def remote_digest(ref):
    """Digest of the newest image for this tag, from the registry (no download)."""
    code, out = run("docker", "buildx", "imagetools", "inspect", ref, "--format", "{{json .Manifest}}", timeout=60)
    if code == 0 and out:
        try:
            return json.loads(out).get("digest")
        except ValueError:
            pass
    return None


def local_digests(image_id):
    code, out = run("docker", "image", "inspect", "-f", "{{json .RepoDigests}}", image_id, timeout=30)
    if code:
        return []
    try:
        return [d.split("@", 1)[1] for d in json.loads(out) if "@" in d]
    except ValueError:
        return []


def images():
    seen, result = {}, []
    for c in containers():
        ref = c["Config"]["Image"]
        if "@sha256:" in ref or ref.startswith(SKIP_IMAGES):
            continue
        labels = c["Config"].get("Labels") or {}
        seen.setdefault(ref, {"image": ref, "running_id": c["Image"], "apps": [],
                              "compose_dir": labels.get("com.docker.compose.project.working_dir")})
        seen[ref]["apps"].append(c["Name"].lstrip("/"))
    for k, (ref, info) in enumerate(seen.items(), 1):
        print(f"[{k}/{len(seen)}] checking {ref} ...", flush=True)
        # Ask the registry for the newest version's digest instead of downloading the image,
        # so checking costs no disk space. Compare with the digest of what's running.
        remote = remote_digest(ref)
        local = local_digests(info.pop("running_id"))
        if remote is None:
            info["error"] = "couldn't check"
        elif not local:
            info["error"] = "built locally, can't compare"
        else:
            info["update"] = remote not in local
        if info.get("update"):
            d = info["compose_dir"]
            info["how"] = (f"cd {d} && docker compose pull && docker compose up -d" if d
                           else f"Recreate {', '.join(info['apps'])} in Portainer")
        result.append(info)
    return result


def os_updates():
    print("checking system updates ...", flush=True)
    run("sudo", "-n", "apt-get", "update", "-qq", timeout=300)  # works only if passwordless sudo; fine if not
    _, out = run("apt", "list", "--upgradable")
    pkgs = [ln.split("/")[0] for ln in out.splitlines() if "/" in ln]
    return {"upgradable": len(pkgs), "security": sum(1 for ln in out.splitlines() if "-security" in ln),
            "reboot": os.path.exists("/var/run/reboot-required")}


def main():
    report = {"checked": dt.datetime.now().astimezone().isoformat(timespec="minutes"),
              "images": images(), "os": os_updates()}
    data = json.dumps(report, indent=1)
    # hand it to Homebase inside its container (its reports folder), no network port needed
    r = subprocess.run(["docker", "exec", "-i", HOMEBASE, "sh", "-c",
                        'cat > "${REPORT_DIR:-/app/reports}/updates.json"'], input=data, text=True)
    n = sum(1 for i in report["images"] if i.get("update"))
    print(f"{n} app update(s), {report['os']['upgradable']} system package(s); sent to {HOMEBASE}"
          + ("" if r.returncode == 0 else " (failed: is the container name right?)"))


if __name__ == "__main__":
    main()
