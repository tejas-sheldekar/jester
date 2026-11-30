package main

import (
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestMain(m *testing.M) {
	if os.Getenv("JESTER_HOOK_TEST_EXEC") == "1" {
		main()
		return
	}
	os.Exit(m.Run())
}

type fixture struct {
	t    *testing.T
	home string
	proc string
	env  mapEnv
}

func newFixture(t *testing.T) *fixture {
	t.Helper()
	f := &fixture{t: t, home: t.TempDir(), proc: t.TempDir(), env: mapEnv{}}
	f.env["HOME"] = f.home
	old := procRoot
	procRoot = f.proc
	t.Cleanup(func() { procRoot = old })
	return f
}

func (f *fixture) fakeProc(pid int, comm string, ppid int) {
	d := filepath.Join(f.proc, itoa(pid))
	os.MkdirAll(d, 0o755)
	os.WriteFile(filepath.Join(d, "stat"), []byte(itoa(pid)+" ("+comm+") S "+itoa(ppid)+" 1 1 0 -1\n"), 0o644)
}

func itoa(n int) string { b, _ := json.Marshal(n); return string(b) }

func (f *fixture) fire(event, stdin string) string {
	var out bytes.Buffer
	run(event, strings.NewReader(stdin), &out, f.env, 500, 4242, 1700000000.5)
	return out.String()
}

func (f *fixture) session(sid string) map[string]any {
	f.t.Helper()
	b, err := os.ReadFile(filepath.Join(f.home, ".cache/jester/sessions", sid+".json"))
	if err != nil {
		f.t.Fatalf("no session file: %v", err)
	}
	var m map[string]any
	if err := json.Unmarshal(b, &m); err != nil {
		f.t.Fatal(err)
	}
	return m
}

func ev(sid, extra string) string {
	return `{"session_id":"` + sid + `","cwd":"/work/proj"` + extra + `}`
}

func TestEvents(t *testing.T) {
	long := strings.Repeat("x", 900)
	cases := []struct {
		name, event, extra string
		want               map[string]any
	}{
		{"start", "SessionStart", ``, map[string]any{"state": "idle", "detail": "session started", "project": "proj", "event": "SessionStart"}},
		{"prompt", "UserPromptSubmit", `,"prompt":"hello\nworld"`, map[string]any{"state": "thinking", "detail": "thinking…", "last_prompt": "hello world"}},
		{"bash", "PreToolUse", `,"tool_name":"Bash","tool_input":{"command":"npm test --watch=false extra"}`, map[string]any{"state": "working", "tool": "Bash", "detail": "running npm test --watch=false"}},
		{"edit", "PreToolUse", `,"tool_name":"Edit","tool_input":{"file_path":"/x/consumer.ts"}`, map[string]any{"detail": "editing consumer.ts"}},
		{"notebook", "PreToolUse", `,"tool_name":"NotebookEdit","tool_input":{"notebook_path":"/x/a.ipynb"}`, map[string]any{"detail": "editing a.ipynb"}},
		{"read", "PreToolUse", `,"tool_name":"Read","tool_input":{"file_path":"/x/y/z.go"}`, map[string]any{"detail": "reading z.go"}},
		{"grep", "PreToolUse", `,"tool_name":"Grep"`, map[string]any{"detail": "searching"}},
		{"web", "PreToolUse", `,"tool_name":"WebFetch"`, map[string]any{"detail": "browsing the web"}},
		{"agent", "PreToolUse", `,"tool_name":"Agent"`, map[string]any{"detail": "delegating to a sub-agent"}},
		{"skill", "PreToolUse", `,"tool_name":"Skill","tool_input":{"skill":"review"}`, map[string]any{"detail": "loading skill review"}},
		{"mcp", "PreToolUse", `,"tool_name":"mcp__github__list"`, map[string]any{"detail": "using list"}},
		{"other", "PreToolUse", `,"tool_name":"Frobnicate"`, map[string]any{"detail": "Frobnicate"}},
		{"ask", "PreToolUse", `,"tool_name":"AskUserQuestion"`, map[string]any{"state": "waiting", "detail": "has a question for you", "waiting_since": 1700000000.5}},
		{"post", "PostToolUse", `,"tool_name":"Bash"`, map[string]any{"state": "working"}},
		{"fail", "PostToolUseFailure", `,"tool_name":"Bash"`, map[string]any{"state": "error", "detail": "Bash failed"}},
		{"notify-perm", "Notification", `,"notification_type":"permission_prompt"`, map[string]any{"state": "waiting", "detail": "needs your OK", "waiting_since": 1700000000.5}},
		{"notify-msg", "Notification", `,"message":"` + strings.Repeat("m", 60) + `"`, map[string]any{"state": "waiting", "detail": strings.Repeat("m", 39) + "…"}},
		{"idle-nudge", "Notification", `,"notification_type":"idle_prompt"`, map[string]any{"idle_nudge": 1700000000.5}},
		{"stop", "Stop", `,"last_assistant_message":"` + long + `"`, map[string]any{"state": "done", "detail": "done ✓", "needs_summary": true, "done_at": 1700000000.5, "last_reply": strings.Repeat("x", 799) + "…"}},
		{"end", "SessionEnd", ``, map[string]any{"state": "ended", "ended": 1700000000.5, "unfinished_end": false}},
		{"unknown", "Whatever", ``, map[string]any{"event": "Whatever", "project": "proj"}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			f := newFixture(t)
			if out := f.fire(c.event, ev("s1", c.extra)); out != "" {
				t.Fatalf("stdout not silent: %q", out)
			}
			s := f.session("s1")
			for k, v := range c.want {
				if s[k] != v {
					t.Errorf("%s = %#v, want %#v", k, s[k], v)
				}
			}
			if s["session_id"] != "s1" || s["cwd"] != "/work/proj" || s["ts"] != 1700000000.5 {
				t.Errorf("base fields wrong: %v", s)
			}
		})
	}
}

func TestPromptsKeepLastThree(t *testing.T) {
	f := newFixture(t)
	for _, p := range []string{"a", "b", "c", "d"} {
		f.fire("UserPromptSubmit", ev("s", `,"prompt":"`+p+`"`))
	}
	got, _ := json.Marshal(f.session("s")["prompts"])
	if string(got) != `["b","c","d"]` {
		t.Fatalf("prompts = %s", got)
	}
}

func TestStateMachine(t *testing.T) {
	f := newFixture(t)
	f.fire("SessionStart", ev("s", ``))
	f.fire("UserPromptSubmit", ev("s", `,"prompt":"go"`))
	f.fire("Notification", ev("s", `,"notification_type":"permission_prompt"`))
	if f.session("s")["waiting_since"] == nil {
		t.Fatal("waiting_since missing")
	}
	f.fire("PostToolUse", ev("s", `,"tool_name":"Bash"`))
	if _, has := f.session("s")["waiting_since"]; has {
		t.Fatal("waiting_since should clear")
	}
	f.fire("PreToolUse", ev("s", `,"tool_name":"Bash"`))
	f.fire("SessionEnd", ev("s", ``))
	if f.session("s")["unfinished_end"] != true {
		t.Fatal("unfinished_end should be true while working")
	}
	f.fire("SessionStart", ev("s", ``))
	if _, has := f.session("s")["ended"]; has {
		t.Fatal("ended should clear on restart")
	}
	f.fire("Stop", ev("s", `,"last_assistant_message":"ok"`))
	f.fire("SessionEnd", ev("s", ``))
	if f.session("s")["unfinished_end"] != false {
		t.Fatal("unfinished_end should be false after done")
	}
}

func TestCwdFallsBackToStored(t *testing.T) {
	f := newFixture(t)
	f.fire("SessionStart", `{"session_id":"s","cwd":"/a/b"}`)
	f.fire("Stop", `{"session_id":"s"}`)
	if s := f.session("s"); s["cwd"] != "/a/b" || s["project"] != "b" {
		t.Fatalf("%v", s)
	}
}

func TestBadInputWritesNothing(t *testing.T) {
	for _, in := range []string{
		"", "not json", "[]", "null", `{}`, `{"session_id":""}`, `{"session_id":5}`,
		`{"session_id":"../evil"}`, `{"session_id":"a/b"}`, `{"session_id":"a b"}`,
	} {
		f := newFixture(t)
		if out := f.fire("Stop", in); out != "" {
			t.Errorf("%q: stdout %q", in, out)
		}
		if _, err := os.Stat(filepath.Join(f.home, ".cache")); err == nil {
			t.Errorf("%q: created cache dir", in)
		}
	}
}

func TestEarlyExits(t *testing.T) {
	f := newFixture(t)
	f.env["JESTER_CHILD"] = "1"
	f.fire("Stop", ev("s", ``))
	if _, err := os.Stat(filepath.Join(f.home, ".cache")); err == nil {
		t.Fatal("JESTER_CHILD should be a no-op")
	}
	f = newFixture(t)
	os.MkdirAll(filepath.Join(f.home, ".cache/jester"), 0o700)
	os.WriteFile(filepath.Join(f.home, ".cache/jester/disabled"), nil, 0o600)
	f.fire("Stop", ev("s", ``))
	if _, err := os.Stat(filepath.Join(f.home, ".cache/jester/sessions")); err == nil {
		t.Fatal("disabled should be a no-op")
	}
}

func TestModesAndNoTempLeft(t *testing.T) {
	f := newFixture(t)
	f.fire("Stop", ev("s", ``))
	dir := filepath.Join(f.home, ".cache/jester/sessions")
	di, _ := os.Stat(dir)
	if di.Mode().Perm() != 0o700 {
		t.Errorf("dir mode %v", di.Mode().Perm())
	}
	fi, _ := os.Stat(filepath.Join(dir, "s.json"))
	if fi.Mode().Perm() != 0o600 {
		t.Errorf("file mode %v", fi.Mode().Perm())
	}
	ents, _ := os.ReadDir(dir)
	if len(ents) != 1 {
		t.Errorf("leftover files: %v", ents)
	}
}

func TestHubNotes(t *testing.T) {
	f := newFixture(t)
	// no hub.json: normal prompt handling, silent
	if out := f.fire("UserPromptSubmit", ev("s", `,"prompt":"jester: buy milk"`)); out != "" {
		t.Fatalf("stdout without hub: %q", out)
	}
	if f.session("s")["state"] != "thinking" {
		t.Fatal("prompt should pass through without hub")
	}
	os.MkdirAll(filepath.Join(f.home, ".config/jester"), 0o700)
	os.WriteFile(filepath.Join(f.home, ".config/jester/hub.json"), []byte(`{"url":"http://x"}`), 0o600)
	out := f.fire("UserPromptSubmit", ev("s2", `,"prompt":"  JESTER:   buy milk 6pm "`))
	var dec map[string]string
	if err := json.Unmarshal([]byte(out), &dec); err != nil {
		t.Fatalf("not json: %q", out)
	}
	if dec["decision"] != "block" || !strings.Contains(dec["reason"], "buy milk 6pm") {
		t.Fatalf("decision %v", dec)
	}
	ents, _ := os.ReadDir(filepath.Join(f.home, ".cache/jester/outbox"))
	if len(ents) != 1 || ents[0].Name() != "1700000000500-4242.json" {
		t.Fatalf("outbox %v", ents)
	}
	p := filepath.Join(f.home, ".cache/jester/outbox", ents[0].Name())
	if st, _ := os.Stat(p); st.Mode().Perm() != 0o600 {
		t.Errorf("outbox mode %v", st.Mode().Perm())
	}
	b, _ := os.ReadFile(p)
	var item map[string]any
	json.Unmarshal(b, &item)
	if item["kind"] != "inbox" || item["text"] != "buy milk 6pm" {
		t.Fatalf("item %v", item)
	}
	if _, err := os.Stat(filepath.Join(f.home, ".cache/jester/sessions/s2.json")); err == nil {
		t.Fatal("blocked prompt must not write a session file")
	}
	// empty note: swallowed silently, nothing queued
	if out := f.fire("UserPromptSubmit", ev("s3", `,"prompt":"jester:   "`)); out != "" {
		t.Fatalf("empty note stdout %q", out)
	}
	// ordinary prompt with a hub: normal state update, silent
	if out := f.fire("UserPromptSubmit", ev("s4", `,"prompt":"hello"`)); out != "" {
		t.Fatalf("stdout %q", out)
	}
	// 500 char clip
	out = f.fire("UserPromptSubmit", ev("s5", `,"prompt":"jester: `+strings.Repeat("q", 700)+`"`))
	if !strings.Contains(out, "block") {
		t.Fatal("no block")
	}
}

func TestParseStat(t *testing.T) {
	cases := []struct {
		in   string
		comm string
		pp   int
		ok   bool
	}{
		{"12 (bash) S 7 12 12 0", "bash", 7, true},
		{"12 (tmux: server) S 1 12", "tmux: server", 1, true},
		{"12 (a) b (c)) S 99 1", "a) b (c)", 99, true},
		{"12 (x) S", "", 0, false},
		{"garbage", "", 0, false},
	}
	for _, c := range cases {
		comm, pp, ok := parseStat(c.in)
		if comm != c.comm || pp != c.pp || ok != c.ok {
			t.Errorf("%q -> %q %d %v", c.in, comm, pp, ok)
		}
	}
}

func TestHostWalk(t *testing.T) {
	f := newFixture(t)
	// claude(500) <- zsh(400) <- weird (term (x))(300) <- i3(200) <- systemd(1)
	f.fakeProc(500, "node", 400)
	f.fakeProc(400, "zsh", 300)
	f.fakeProc(300, "alacritty (x) y", 200)
	f.fakeProc(200, "i3", 1)
	f.env["WINDOWID"] = "12345"
	f.fire("SessionStart", ev("s", ``))
	s := f.session("s")
	if got, _ := json.Marshal(s["ancestors"]); string(got) != "[500,400,300,200]" {
		t.Errorf("ancestors %s", got)
	}
	if s["host_pid"] != 300.0 || s["host_app"] != "alacritty (x) y" || s["window_id"] != 12345.0 {
		t.Errorf("host fields %v", s)
	}
}

func TestHostTermProgramAndBadWindowID(t *testing.T) {
	f := newFixture(t)
	f.fakeProc(500, "zsh", 400)
	f.fakeProc(400, "kitty", 1)
	f.env["TERM_PROGRAM"] = "vscode"
	f.env["WINDOWID"] = "nope"
	f.fire("SessionStart", ev("s", ``))
	s := f.session("s")
	if s["host_app"] != "vscode" || s["host_pid"] != 400.0 || s["window_id"] != 0.0 {
		t.Errorf("%v", s)
	}
}

func TestHostComputedOnce(t *testing.T) {
	f := newFixture(t)
	f.fakeProc(500, "zsh", 400)
	f.fakeProc(400, "kitty", 1)
	f.fire("SessionStart", ev("s", ``))
	os.RemoveAll(f.proc)
	f.env["WINDOWID"] = "99"
	f.fire("Stop", ev("s", ``))
	s := f.session("s")
	if s["host_pid"] != 400.0 || s["host_app"] != "kitty" || s["window_id"] != 0.0 {
		t.Errorf("host should not be recomputed: %v", s)
	}
}

func TestHostUnreadableProc(t *testing.T) {
	f := newFixture(t)
	f.fire("SessionStart", ev("s", ``))
	s := f.session("s")
	if s["host_pid"] != 0.0 || s["host_app"] != "" || s["window_id"] != 0.0 {
		t.Errorf("%v", s)
	}
	if got, _ := json.Marshal(s["ancestors"]); string(got) != "[]" {
		t.Errorf("ancestors %s", got)
	}
}

func TestHostHopLimit(t *testing.T) {
	f := newFixture(t)
	for i := 0; i < 40; i++ {
		f.fakeProc(500+i, "sh", 501+i)
	}
	f.fire("SessionStart", ev("s", ``))
	if a, _ := f.session("s")["ancestors"].([]any); len(a) != 30 {
		t.Fatalf("ancestors len %d", len(a))
	}
}

func TestClip(t *testing.T) {
	if clip("  a\nb  ", 10) != "a b" || clip("abcdef", 4) != "abc…" || clip("abcd", 4) != "abcd" || clip("", 3) != "" {
		t.Fatal("clip")
	}
}

// Real binary behaviour: exit code 0 and silent stdout/stderr on junk, via re-exec of the test binary.
func TestBinaryExitAndSilence(t *testing.T) {
	for _, in := range []string{"", "garbage", `{"session_id":"x"}`, ev("ok", `,"tool_name":"Bash"`)} {
		home := t.TempDir()
		cmd := exec.Command(os.Args[0], "PreToolUse")
		cmd.Env = []string{"JESTER_HOOK_TEST_EXEC=1", "HOME=" + home}
		cmd.Stdin = strings.NewReader(in)
		var so, se bytes.Buffer
		cmd.Stdout, cmd.Stderr = &so, &se
		if err := cmd.Run(); err != nil {
			t.Errorf("%q: exit error %v", in, err)
		}
		if so.Len() != 0 || se.Len() != 0 {
			t.Errorf("%q: output %q / %q", in, so.String(), se.String())
		}
	}
}
