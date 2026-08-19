#!/usr/bin/env python3
"""
editor.py -- fill in HackerRank challenge details from a markdown file.

You supply the markdown. This finds each challenge on HackerRank by its title
and updates its fields to match. It EDITS existing challenges -- it never
creates one, so running it twice does not produce duplicates.

    python editor.py yourfile.md                 show what it matched + what would change
    python editor.py yourfile.md --apply         actually write it
    python editor.py yourfile.md --apply --tests also replace the test cases
    python editor.py yourfile.md --only "LC94"   just the entries whose title contains this
    python editor.py yourfile.md --samples 3     how many cases students can see (default 2)

SAMPLE CASES: a zip upload always lands with every case marked sample=false, so
students see no examples at all. With --tests, the first --samples cases are
flagged as samples afterwards in a separate call. Put your clearest cases FIRST
in the markdown: those are the ones students will see.

EXPECTED MARKDOWN (same shape the old automator used):

    ## Classwork: LC94 Binary Tree Inorder Traversal

    **Problem Statement**
    Given the root of a binary tree, return its inorder traversal.

    **Input Format**
    One line, level order, `null` for a missing child.

    **Output Format**
    The traversal, space separated.

    **Constraints**
    - 0 <= N <= 10^4

    **Sample Input 1**
    ```
    1 null 2 3
    ```
    **Sample Output 1**
    ```
    1 3 2
    ```

Sample blocks are optional and only used with --tests.

SETUP -- Chrome must be running with debugging on a NON-default profile
(Chrome 136+ refuses the debug port on your normal profile):

    chrome.exe --remote-debugging-port=9222 --user-data-dir="%USERPROFILE%\\chrome-debug-profile"

Log in to HackerRank once in that window.
"""

import base64
import io
import json
import os
import re
import sys
import time
import zipfile

DEBUGGER = "127.0.0.1:9222"

# The four statement boxes on the edit page are CodeMirror editors, in exactly
# this order. Verified by reading each editor and matching it to the REST API.
FIELDS = ["problem_statement", "input_format", "constraints", "output_format"]
HEADINGS = {
    "problem_statement": "Problem Statement",
    "input_format": "Input Format",
    "constraints": "Constraints",
    "output_format": "Output Format",
}


# ---------------------------------------------------------------- markdown ---
def parse_md(path):
    with open(path, encoding="utf-8") as f:
        text = f.read().replace("\r\n", "\n")

    entries = []
    for chunk in text.split("\n## ")[1:]:
        lines = chunk.split("\n")
        title = lines[0].strip()
        body = "\n".join(lines[1:])

        e = {"title": title}
        for key, head in HEADINGS.items():
            m = re.search(r"^\*\*%s\*\*\s*\n(.*?)(?=\n\*\*|\Z)" % re.escape(head),
                          body, re.S | re.M)
            e[key] = m.group(1).strip() if m else ""

        ins = re.findall(r"\*\*Sample Input \d+\*\*\s*\n```(?:\w+)?\n(.*?)\n```", body, re.S)
        outs = re.findall(r"\*\*Sample Output \d+\*\*\s*\n```(?:\w+)?\n(.*?)\n```", body, re.S)
        e["tests"] = [(a.strip("\n"), b.strip("\n")) for a, b in zip(ins, outs)]
        entries.append(e)
    return entries


# ------------------------------------------------------------------ browser ---
def connect():
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from webdriver_manager.chrome import ChromeDriverManager

    o = Options()
    o.add_experimental_option("debuggerAddress", DEBUGGER)
    try:
        d = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=o)
    except Exception as ex:
        print("Cannot reach Chrome on %s." % DEBUGGER)
        print("Start it with start-chrome.bat and log in to HackerRank.")
        print("(%s)" % ex)
        sys.exit(1)
    if "hackerrank.com" not in (d.current_url or ""):
        d.get("https://www.hackerrank.com/administration/challenges")
        time.sleep(3)
    return d


def api(d, path, method="GET"):
    r = d.execute_async_script("""
        var p = arguments[0], cb = arguments[arguments.length - 1];
        fetch(p, {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
          .then(function (r) { return r.text().then(function (t) {
              return {http: r.status, body: t}; }); })
          .then(cb).catch(function (e) { cb({http: 0, body: String(e)}); });
    """, path)
    if r["http"] != 200:
        raise RuntimeError("HTTP %s on %s" % (r["http"], path))
    return json.loads(r["body"])


def all_challenges(d):
    total = api(d, "/rest/administration/challenges?offset=0&limit=1")["total"]
    rows, off = [], 0
    while off < total:
        got = api(d, "/rest/administration/challenges?offset=%d&limit=100" % off).get("models") or []
        if not got:
            break
        rows.extend(got)
        off += len(got)
    return rows


# ----------------------------------------------------------------- matching ---
def norm(s):
    s = (s or "").strip().lower()
    s = re.sub(r"^(classwork|homework|practice)\s*:\s*", "", s)
    s = re.sub(r"\((gfg|geeksforgeeks|leetcode)\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"\s+\d+$", "", s)          # HackerRank's collision counter
    return s


def norm_nolc(s):
    return re.sub(r"^lc\d+\s*", "", norm(s)).strip()


def build_index(rows):
    idx = {}
    for r in rows:
        for k in {norm(r["name"]), norm_nolc(r["name"])}:
            idx.setdefault(k, []).append(r)
    return idx


def find(idx, title):
    """Exact-ish first, then without the LeetCode number. None if unclear."""
    for k in (norm(title), norm_nolc(title)):
        hits = idx.get(k) or []
        if len(hits) == 1:
            return hits[0], None
        if len(hits) > 1:
            return None, "matches %d challenges: %s" % (
                len(hits), ", ".join(str(h["id"]) for h in hits))
    return None, "no challenge with this title"


# --------------------------------------------------------------------- write ---
SET_JS = """
  var p = arguments[0], order = arguments[1];
  var out = {cm: 0, name: false};
  var n = document.getElementById('name');
  if (n) {
      n.value = p.title;
      n.dispatchEvent(new Event('input',  {bubbles: true}));
      n.dispatchEvent(new Event('change', {bubbles: true}));
      out.name = true;
  }
  var cms = document.querySelectorAll('.CodeMirror');
  out.cm = cms.length;
  for (var i = 0; i < order.length && i < cms.length; i++) {
      if (cms[i].CodeMirror) cms[i].CodeMirror.setValue(p[order[i]] || '');
  }
  return out;
"""

SAVE_JS = """
  var b = Array.from(document.querySelectorAll('button, a')).filter(function (x) {
      var r = x.getBoundingClientRect();
      return (x.innerText || '').trim().toLowerCase() === 'save changes'
             && r.width > 0 && r.height > 0; });
  if (!b.length) return false;
  b[b.length - 1].scrollIntoView({block: 'center'});
  b[b.length - 1].click();
  return true;
"""

# A bare fetch() gets HTTP 403: this is a Rails backend and every
# non-GET needs the CSRF token. The admin's own jQuery adds it globally, so
# the page never has to think about it -- we do. Send it both ways, as the
# X-CSRF-Token header and as the form field named by <meta name="csrf-param">,
# because either is accepted.
UPLOAD_JS = """
  var path = arguments[0], b64 = arguments[1], cb = arguments[arguments.length - 1];
  try {
      var m = document.querySelector('meta[name="csrf-token"]');
      var token = m ? m.getAttribute('content') : '';
      var pm = document.querySelector('meta[name="csrf-param"]');
      var param = (pm && pm.getAttribute('content')) || 'authenticity_token';
      if (!token) { cb({http: 0, body: 'no csrf-token meta tag on this page'}); return; }

      var bin = atob(b64), bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      var fd = new FormData();
      fd.append(param, token);
      fd.append('zip_file', new Blob([bytes], {type: 'application/zip'}), 'testcases.zip');

      fetch(path, {
          method: 'POST', body: fd, credentials: 'same-origin',
          headers: {'X-CSRF-Token': token, 'X-Requested-With': 'XMLHttpRequest'}
      })
        .then(function (r) { return r.text().then(function (t) {
            return {http: r.status, body: t.slice(0, 300)}; }); })
        .then(cb).catch(function (e) { cb({http: 0, body: String(e)}); });
  } catch (e) { cb({http: 0, body: String(e)}); }
"""


# Marking a test case as a "sample" -- the ones a student can actually see -- is
# a SEPARATE call from uploading it. A zip upload always lands with sample=false,
# which is why pushed challenges showed no sample cases at all. Payload shape and
# the comma-separated id list in the URL both come from the admin's own JS.
MARK_SAMPLES_JS = """
  var path = arguments[0], changes = arguments[1], cb = arguments[arguments.length - 1];
  try {
      var m = document.querySelector('meta[name="csrf-token"]');
      var token = m ? m.getAttribute('content') : '';
      var pm = document.querySelector('meta[name="csrf-param"]');
      var param = (pm && pm.getAttribute('content')) || 'authenticity_token';
      if (!token) { cb({http: 0, body: 'no csrf-token meta tag'}); return; }

      var body = 'changes=' + encodeURIComponent(changes)
               + '&' + param + '=' + encodeURIComponent(token);

      fetch(path, {
          method: 'PUT', body: body, credentials: 'same-origin',
          headers: {
              'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
              'X-CSRF-Token': token,
              'X-Requested-With': 'XMLHttpRequest'
          }
      })
        .then(function (r) { return r.text().then(function (t) {
            return {http: r.status, body: t.slice(0, 300)}; }); })
        .then(cb).catch(function (e) { cb({http: 0, body: String(e)}); });
  } catch (e) { cb({http: 0, body: String(e)}); }
"""


def mark_samples(d, cid, count):
    """Flag the first `count` test cases as samples so students can see them."""
    cases = api(d, "/rest/administration/challenges/%s/test_cases" % cid).get("models") or []
    if not cases:
        return "no test cases to mark"
    pick = cases[:max(0, count)]
    if not pick:
        return "nothing to mark"

    changes = {"auto_generate_sample_cases": True, "test_cases": {}}
    for t in pick:
        changes["test_cases"][str(t["id"])] = {
            "sample": True,
            "additional": bool(t.get("additional")),
            "score": int(t.get("score") or 10),
        }
    ids = ",".join(str(t["id"]) for t in pick)
    path = "/rest/administration/challenges/%s/test_cases/%s" % (cid, ids)

    res = d.execute_async_script(MARK_SAMPLES_JS, path, json.dumps(changes))
    if res["http"] not in (200, 201):
        return "FAILED HTTP %s %s" % (res["http"], res["body"][:120])

    time.sleep(2)
    after = api(d, "/rest/administration/challenges/%s/test_cases" % cid).get("models") or []
    n = sum(1 for t in after if t.get("sample"))
    if n == len(pick):
        return "%d marked as sample" % n
    return "asked for %d samples, %d are flagged -- check manually" % (len(pick), n)


def field(model, key):
    v = (model.get("problem_statement_fields") or {}).get(key)
    return "" if v in (None, "null") else str(v)


def same(a, b):
    def n(x):
        return "\n".join(l.rstrip() for l in (x or "").replace("\r\n", "\n").split("\n")).strip()
    return n(a) == n(b)


def make_zip(tests):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i, (a, b) in enumerate(tests):
            z.writestr("input/input%02d.txt" % i, a if a.endswith("\n") else a + "\n")
            z.writestr("output/output%02d.txt" % i, b if b.endswith("\n") else b + "\n")
    return buf.getvalue()


# ---------------------------------------------------------------------- main ---
def main():
    args = [a for a in sys.argv[1:]]
    md = next((a for a in args if a.lower().endswith(".md")), None)
    if not md:
        print(__doc__)
        return 1
    if not os.path.exists(md):
        print("No such file: %s" % md)
        return 1

    apply_ = "--apply" in args
    do_tests = "--tests" in args
    only = None
    n_samples = 2
    for i, a in enumerate(sys.argv):
        if a == "--only" and i + 1 < len(sys.argv):
            only = sys.argv[i + 1].lower()
        if a == "--samples" and i + 1 < len(sys.argv):
            try:
                n_samples = int(sys.argv[i + 1])
            except ValueError:
                pass

    entries = parse_md(md)
    if only:
        entries = [e for e in entries if only in e["title"].lower()]
    print("%s: %d entries" % (os.path.basename(md), len(entries)))
    if not entries:
        return 1

    d = connect()
    print("Reading the challenge list...")
    idx = build_index(all_challenges(d))
    print("%s -- %d entries to process" % ("APPLYING" if apply_ else "DRY RUN", len(entries)))
    print()

    unmatched, nochange, todo = [], 0, []

    for e in entries:
        hit, why = find(idx, e["title"])
        if not hit:
            unmatched.append((e["title"], why))
            continue

        model = api(d, "/rest/administration/challenges/%s" % hit["id"])["model"]
        diffs = [f for f in FIELDS if not same(field(model, f), e[f])]
        if (model.get("name") or "").strip() != e["title"]:
            diffs.append("name")
        # With --tests the entry is still in scope when the text already matches:
        # the API only exposes test-case SIZES, not their content, so there is no
        # way to tell correct data from fabricated data of the same shape.
        if not diffs and not (do_tests and e["tests"]):
            nochange += 1
            continue
        todo.append((e, hit, diffs))

    print("matched and already correct : %d" % nochange)
    print("matched and needs work      : %d" % len(todo))
    print("not matched                 : %d" % len(unmatched))
    if unmatched:
        print()
        print("--- NOT MATCHED (nothing will be written for these) ---")
        for t, why in unmatched:
            print("  %-58s %s" % (t[:58], why))

    if not todo:
        print()
        print("Nothing to update.")
        return 0

    print()
    ok = failed = 0
    for e, hit, diffs in todo:
        print("id=%-8s %s" % (hit["id"], e["title"][:52]))
        if diffs:
            print("   differs: %s" % ", ".join(diffs))
        else:
            print("   text already correct")
        if do_tests and e["tests"]:
            print("   %d test cases to upload" % len(e["tests"]))
        if not apply_:
            continue

        # Always land on the edit page: the CSRF token comes from the live
        # document, and the upload needs a fresh one.
        d.get("https://www.hackerrank.com/administration/challenges/edit/%s/details" % hit["id"])
        time.sleep(6)

        if diffs:
            rep = d.execute_script(SET_JS, e, FIELDS)
            if rep["cm"] != len(FIELDS) or not rep["name"]:
                print("   SKIPPED: found %d editors, expected %d" % (rep["cm"], len(FIELDS)))
                failed += 1
                continue
            if not d.execute_script(SAVE_JS):
                print("   SKIPPED: no 'Save Changes' button")
                failed += 1
                continue
            time.sleep(5)

            # Read it back and compare. Checking "is the box non-empty" is useless
            # on an edit page -- the old text is still there, so it always passes.
            after = api(d, "/rest/administration/challenges/%s" % hit["id"])["model"]
            bad = [f for f in FIELDS if not same(field(after, f), e[f])]
            if (after.get("name") or "").strip() != e["title"]:
                bad.append("name")
            if bad:
                print("   FAILED verification: %s" % ", ".join(bad))
                failed += 1
                continue
            print("   saved and verified")
            ok += 1

        if do_tests and e["tests"]:
            before = len(api(d, "/rest/administration/challenges/%s/test_cases"
                             % hit["id"]).get("models") or [])
            res = d.execute_async_script(
                UPLOAD_JS,
                "/rest/administration/challenges/%s/test_cases/upload_zip" % hit["id"],
                base64.b64encode(make_zip(e["tests"])).decode("ascii"))
            if res["http"] not in (200, 201):
                print("   test upload FAILED HTTP %s" % res["http"])
                if res["http"] == 403:
                    print("           403 means the CSRF token was rejected.")
                failed += 1
                continue
            time.sleep(4)
            now = len(api(d, "/rest/administration/challenges/%s/test_cases"
                          % hit["id"]).get("models") or [])
            if now == len(e["tests"]):
                print("   test cases replaced: %d" % now)
                print("   samples: %s" % mark_samples(d, hit["id"], n_samples))
                if not diffs:
                    ok += 1          # tests-only run still counts as work done
            elif now == before + len(e["tests"]):
                print("   test cases APPENDED: %d -> %d. The %d old ones are still "
                      "attached." % (before, now, before))
                failed += 1
            else:
                print("   test cases: %d -> %d (sent %d) -- check manually"
                      % (before, now, len(e["tests"])))
                failed += 1

    print()
    if apply_:
        print("%d saved, %d failed" % (ok, failed))
    else:
        print("Dry run. Re-run with --apply to write.")
        if not do_tests:
            print("Add --tests to also replace test cases from the Sample blocks.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
