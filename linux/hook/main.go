// jester-hook: Claude Code hook -> per-session state file for the Jester mascot (Linux build).
// usage: jester-hook <EventName>   (hook JSON on stdin)
// Contract: never print to stdout (except the block decision for "jester:" notes, only when a hub is configured),
// always exit 0, finish in a few ms, no subprocesses. Port of mac/app/jester-hook.swift.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
)

var (
	sidRe  = regexp.MustCompile(`^[A-Za-z0-9._-]+$`)
	noteRe = regexp.MustCompile(`(?i)^\s*jester:\s*`)
	// procRoot is a variable so tests can point it at a fake /proc.
	procRoot = "/proc"
)

// Names that never count as the window-owning host (init/session plumbing).
var skipComm = map[string]bool{
	"systemd": true, "i3": true, "init": true, "(sd-pam)": true, "login": true,
	"gdm-session-wor": true, "gdm-wayland-ses": true, "gdm-x-session": true,
	"lightdm": true, "sddm": true, "sddm-helper": true, "startx": true, "xinit": true,
}

type env interface{ Get(string) (string, bool) }

type osEnv struct{}

func (osEnv) Get(k string) (string, bool) { return os.LookupEnv(k) }

type mapEnv map[string]string

func (m mapEnv) Get(k string) (string, bool) { v, ok := m[k]; return v, ok }

func main() {
	defer func() { recover(); os.Exit(0) }()
	event := "unknown"
	if len(os.Args) > 1 {
		event = os.Args[1]
	}
	run(event, os.Stdin, os.Stdout, osEnv{}, os.Getppid(), os.Getpid(), float64(time.Now().UnixNano())/1e9)
}

func clip(s string, n int) string {
	one := strings.TrimFunc(strings.ReplaceAll(s, "\n", " "), func(r rune) bool {
		return r == '\t' || unicode.Is(unicode.Zs, r)
	})
	rs := []rune(one)
	if len(rs) > n {
		return string(rs[:n-1]) + "…"
	}
	return one
}

func prefix(s string, n int) string {
	rs := []rune(s)
	if len(rs) > n {
		return string(rs[:n])
	}
	return s
}

func baseName(p string) string {
	p = strings.TrimRight(p, "/")
	if p == "" {
		return ""
	}
	return filepath.Base(p)
}

func str(m map[string]any, k string) (string, bool) { v, ok := m[k].(string); return v, ok }

func run(event string, stdin io.Reader, stdout io.Writer, e env, ppid, pid int, now float64) {
	if _, ok := e.Get("JESTER_CHILD"); ok {
		return
	}
	home, _ := e.Get("HOME")
	if home == "" {
		home, _ = os.UserHomeDir()
	}
	base := home + "/.cache/jester"
	sessionsDir := base + "/sessions"
	if _, err := os.Stat(base + "/disabled"); err == nil {
		return
	}
	raw, _ := io.ReadAll(stdin)
	var input map[string]any
	if json.Unmarshal(raw, &input) != nil || input == nil {
		return
	}
	sid, ok := str(input, "session_id")
	if !ok || sid == "" || !sidRe.MatchString(sid) {
		return
	}
	now = float64(int64(now*1e6)) / 1e6

	os.MkdirAll(sessionsDir, 0o700)

	// Optional hub: "jester: buy milk 6pm" is queued in the outbox and the prompt is blocked.
	if event == "UserPromptSubmit" {
		if _, err := os.Stat(home + "/.config/jester/hub.json"); err == nil {
			if prompt, ok := str(input, "prompt"); ok {
				if loc := noteRe.FindStringIndex(prompt); loc != nil {
					text := strings.TrimSpace(prompt[loc[1]:])
					if text != "" {
						outbox := base + "/outbox"
						os.MkdirAll(outbox, 0o700)
						item := map[string]any{"kind": "inbox", "text": prefix(text, 500), "ts": now}
						if data, err := json.Marshal(item); err == nil {
							writeFile(fmt.Sprintf("%s/%d-%d.json", outbox, int64(now*1000), pid), data)
						}
						reply := map[string]any{"decision": "block", "reason": "📝 Sent to Jester (not sent to Claude): " + prefix(text, 80)}
						if out, err := marshal(reply); err == nil {
							stdout.Write(out)
						}
					}
					return
				}
			}
		}
	}

	path := sessionsDir + "/" + sid + ".json"
	s := map[string]any{}
	if b, err := os.ReadFile(path); err == nil {
		var old map[string]any
		if json.Unmarshal(b, &old) == nil && old != nil {
			s = old
		}
	}

	if _, has := s["host_pid"]; !has {
		hostInfo(s, e, ppid)
	}

	cwd, ok := str(input, "cwd")
	if !ok {
		cwd, _ = str(s, "cwd")
	}
	s["session_id"] = sid
	s["cwd"] = cwd
	s["project"] = baseName(cwd)
	s["event"] = event
	s["ts"] = now
	if t, ok := str(input, "transcript_path"); ok {
		s["transcript"] = t
	}

	tool, _ := str(input, "tool_name")
	ti, _ := input["tool_input"].(map[string]any)
	toolDetail := func() string {
		switch tool {
		case "Bash":
			cmd, _ := str(ti, "command")
			words := strings.FieldsFunc(cmd, func(r rune) bool { return r == ' ' })
			if len(words) > 3 {
				words = words[:3]
			}
			return "running " + clip(strings.Join(words, " "), 28)
		case "Edit", "Write", "MultiEdit", "NotebookEdit":
			p, ok := str(ti, "file_path")
			if !ok {
				p, _ = str(ti, "notebook_path")
			}
			return "editing " + clip(baseName(p), 26)
		case "Read":
			p, _ := str(ti, "file_path")
			return "reading " + clip(baseName(p), 26)
		case "Grep", "Glob":
			return "searching"
		case "WebFetch", "WebSearch":
			return "browsing the web"
		case "Agent", "Task":
			return "delegating to a sub-agent"
		case "Skill":
			sk, _ := str(ti, "skill")
			return "loading skill " + clip(sk, 20)
		case "AskUserQuestion":
			return "has a question for you"
		}
		if strings.HasPrefix(tool, "mcp__") {
			parts := strings.FieldsFunc(tool, func(r rune) bool { return r == '_' })
			second := ""
			if len(parts) > 2 {
				second = parts[2]
			}
			return "using " + clip(second, 20)
		}
		return clip(tool, 28)
	}
	del := func(k string) { delete(s, k) }

	switch event {
	case "SessionStart":
		s["state"] = "idle"
		s["detail"] = "session started"
		s["started"] = now
		del("ended")
	case "UserPromptSubmit":
		s["state"] = "thinking"
		s["detail"] = "thinking…"
		s["turn_started"] = now
		pr, _ := str(input, "prompt")
		p := clip(pr, 300)
		prompts := []string{}
		if arr, ok := s["prompts"].([]any); ok {
			good := true
			var tmp []string
			for _, v := range arr {
				sv, isStr := v.(string)
				if !isStr {
					good = false
					break
				}
				tmp = append(tmp, sv)
			}
			if good {
				prompts = tmp
			}
		}
		if p != "" {
			prompts = append(prompts, p)
		}
		if len(prompts) > 3 {
			prompts = prompts[len(prompts)-3:]
		}
		s["prompts"] = prompts
		s["last_prompt"] = clip(p, 120)
		del("waiting_since")
	case "PreToolUse":
		if tool == "AskUserQuestion" {
			s["state"] = "waiting"
			s["waiting_since"] = now
		} else {
			s["state"] = "working"
			del("waiting_since")
		}
		s["tool"] = tool
		s["detail"] = toolDetail()
	case "PostToolUse":
		s["state"] = "working"
		del("waiting_since")
	case "PostToolUseFailure":
		s["state"] = "error"
		s["detail"] = clip(tool, 20) + " failed"
	case "Notification":
		kind, _ := str(input, "notification_type")
		if kind == "idle_prompt" {
			s["idle_nudge"] = now
		} else {
			s["state"] = "waiting"
			if _, has := s["waiting_since"]; !has {
				s["waiting_since"] = now
			}
			if kind == "permission_prompt" {
				s["detail"] = "needs your OK"
			} else {
				msg, _ := str(input, "message")
				s["detail"] = clip(msg, 40)
			}
		}
	case "Stop":
		s["state"] = "done"
		s["detail"] = "done ✓"
		s["done_at"] = now
		msg, _ := str(input, "last_assistant_message")
		s["last_reply"] = clip(msg, 800)
		s["needs_summary"] = true
		del("waiting_since")
	case "SessionEnd":
		prev, _ := str(s, "state")
		s["unfinished_end"] = prev == "thinking" || prev == "working" || prev == "waiting"
		s["state"] = "ended"
		s["ended"] = now
	}

	if data, err := marshal(s); err == nil {
		tmp := path + ".tmp" + strconv.Itoa(pid)
		if writeFile(tmp, data) == nil {
			if os.Rename(tmp, path) != nil {
				os.Remove(tmp)
			}
		}
	}
}

// marshal: compact JSON, sorted keys, no HTML escaping.
func marshal(v any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimRight(buf.Bytes(), "\n"), nil
}

func writeFile(path string, data []byte) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	f.Chmod(0o600)
	_, err = f.Write(data)
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		os.Remove(path)
	}
	return err
}

// readStat returns comm and ppid from /proc/<pid>/stat. comm sits in parentheses and may itself
// contain spaces or parentheses, so everything is parsed from the LAST ')'.
func readStat(pid int) (comm string, ppid int, ok bool) {
	b, err := os.ReadFile(procRoot + "/" + strconv.Itoa(pid) + "/stat")
	if err != nil {
		return "", 0, false
	}
	return parseStat(string(b))
}

func parseStat(s string) (string, int, bool) {
	l := strings.LastIndexByte(s, ')')
	f := strings.IndexByte(s, '(')
	if l < 0 || f < 0 || f > l {
		return "", 0, false
	}
	fields := strings.Fields(s[l+1:])
	if len(fields) < 2 {
		return "", 0, false
	}
	pp, err := strconv.Atoi(fields[1])
	if err != nil {
		return "", 0, false
	}
	return s[f+1 : l], pp, true
}

// hostInfo fills ancestors, window_id, host_app, host_pid (Linux stand-in for the Mac .app walk).
func hostInfo(s map[string]any, e env, ppid int) {
	ancestors := []int{}
	hostPid, hostComm := 0, ""
	pid := ppid
	for hops := 0; pid > 1 && hops < 30; hops++ {
		comm, pp, ok := readStat(pid)
		if !ok {
			break
		}
		ancestors = append(ancestors, pid)
		if !skipComm[comm] {
			hostPid, hostComm = pid, comm // keeps the outermost match
		}
		pid = pp
	}
	wid := 0
	if w, ok := e.Get("WINDOWID"); ok {
		if n, err := strconv.ParseInt(strings.TrimSpace(w), 10, 64); err == nil && n > 0 {
			wid = int(n)
		}
	}
	app := hostComm
	if tp, ok := e.Get("TERM_PROGRAM"); ok && tp != "" {
		app = tp
	}
	s["ancestors"] = ancestors
	s["window_id"] = wid
	s["host_app"] = app
	s["host_pid"] = hostPid
}
