// Command audit evaluates normalized snapshots. It has no cluster client.
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"
)

type Identity struct {
	Namespace string `json:"namespace"`
	Run       string `json:"run_id"`
	Task      string `json:"task_id"`
	Attempt   string `json:"attempt_id"`
	UID       string `json:"pod_uid"`
}

func (i Identity) complete() bool {
	for _, v := range []string{i.Namespace, i.Run, i.Task, i.Attempt, i.UID} {
		if v == "" || v != strings.TrimSpace(v) {
			return false
		}
	}
	return true
}

type Task struct {
	Identity
	State   string `json:"state"`
	Message string `json:"lifecycle_message"`
}

type Executor struct {
	Identity
	Phase  string `json:"phase"`
	Reason string `json:"reason"`
}

type Snapshot struct {
	Name     string   `json:"name"`
	Expected string   `json:"expected,omitempty"`
	Settled  bool     `json:"after_observation_window"`
	Task     Task     `json:"task"`
	Executor Executor `json:"executor"`
}

func verdict(s Snapshot) string {
	t, p := s.Task, s.Executor
	if !t.complete() || !p.complete() {
		return "insufficient_identity"
	}
	if t.Identity != p.Identity {
		return "unmatched_evidence"
	}
	if !s.Settled {
		return "wait_for_observation"
	}
	msg := strings.TrimSpace(t.Message)
	reason, _, _ := strings.Cut(msg, ":")
	if p.Phase == "Succeeded" && t.State == "SUCCEEDED" {
		if msg != "" {
			return "unexpected_warning"
		}
		return "consistent"
	}
	if p.Phase == "Failed" && p.Reason == "OOMKilled" {
		switch t.State {
		case "RUNNING":
			return "possible_stale_running"
		case "FAILED":
			trimmed := strings.TrimPrefix(msg, "main: ")
			first, _, _ := strings.Cut(trimmed, ":")
			if first == "OOMKilled" || first == "OOMKilled (exit code 137)" {
				return "consistent"
			}
			return "check_diagnostic"
		default:
			return "check_state"
		}
	}
	isPull := func(r string) bool { return r == "ImagePullBackOff" || r == "ErrImagePull" }
	if p.Phase == "Pending" && (isPull(p.Reason) || p.Reason == "Unschedulable") {
		if t.State != "RUNNING" && t.State != "PENDING" {
			return "review_timeout_or_state"
		}
		if reason == p.Reason || (isPull(reason) && isPull(p.Reason)) {
			return "warning_visible"
		}
		return "check_diagnostic"
	}
	return "out_of_scope"
}

func read(r io.Reader) ([]Snapshot, error) {
	var cases []Snapshot
	d := json.NewDecoder(r)
	d.DisallowUnknownFields()
	if err := d.Decode(&cases); err != nil || len(cases) == 0 {
		return nil, errors.New("expected a nonempty array of snapshots")
	}
	if d.Decode(new(any)) != io.EOF {
		return nil, errors.New("trailing input")
	}
	return cases, nil
}

func run(input io.Reader, output, diagnostic io.Writer) int {
	cases, err := read(input)
	if err != nil {
		fmt.Fprintln(diagnostic, err)
		return 2
	}
	var results []string
	code := 0
	for i, s := range cases {
		v := verdict(s)
		results = append(results, v)
		if s.Expected != "" && s.Expected != v {
			fmt.Fprintf(diagnostic, "unexpected verdict at row %d\n", i+1)
			code = 1
		}
	}
	if err := json.NewEncoder(output).Encode(results); err != nil {
		return 2
	}
	return code
}

func main() {
	os.Exit(run(os.Stdin, os.Stdout, os.Stderr))
}
