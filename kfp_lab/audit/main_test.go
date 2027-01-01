package main

import (
	"os"
	"strings"
	"testing"
)

func TestContract(t *testing.T) {
	f, err := os.Open("../synthetic.json")
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	cases, err := read(f)
	if err != nil {
		t.Fatal(err)
	}
	for _, s := range cases {
		t.Run(s.Name, func(t *testing.T) {
			if got := verdict(s); got != s.Expected {
				t.Fatalf("got %s, want %s", got, s.Expected)
			}
		})
	}
}

func TestRejectInvalid(t *testing.T) {
	for _, input := range []string{"", "null", "[]", "[{}]{}", `[{"state":"FAILED"}]`} {
		if _, err := read(strings.NewReader(input)); err == nil {
			t.Fatal(input)
		}
	}
}

func FuzzIdentity(f *testing.F) {
	f.Add("old", "pod-1", "RUNNING")
	f.Add("2", "pod-2", "SUCCEEDED")
	f.Fuzz(func(t *testing.T, attempt, uid, state string) {
		id := Identity{"ns", "run", "task", "2", "pod-2"}
		s := Snapshot{Settled: true, Task: Task{id, state, ""}, Executor: Executor{id, "Failed", "OOMKilled"}}
		s.Executor.Attempt, s.Executor.UID = attempt, uid
		if id != s.Executor.Identity {
			v := verdict(s)
			if v != "unmatched_evidence" && v != "insufficient_identity" {
				t.Fatalf("cross-attempt diagnosis: %s", v)
			}
		}
	})
}

func TestExitCodesAndRedaction(t *testing.T) {
	for _, tc := range []struct {
		input string
		code  int
	}{
		{`[{"name":"private note"}]`, 0},
		{`[{"expected":"consistent","name":"private note"}]`, 1},
		{`{"invalid":"private note"}`, 2},
	} {
		var out, diagnostic strings.Builder
		if got := run(strings.NewReader(tc.input), &out, &diagnostic); got != tc.code {
			t.Fatalf("got %d, want %d", got, tc.code)
		}
		if strings.Contains(out.String()+diagnostic.String(), "private note") {
			t.Fatal("input echoed")
		}
	}
}

func TestOldFailureBetweenSuccessfulSnapshots(t *testing.T) {
	id := Identity{"ns", "run", "task", "2", "pod-2"}
	s := Snapshot{Settled: true, Task: Task{id, "SUCCEEDED", ""}, Executor: Executor{id, "Succeeded", "Completed"}}
	old := s
	old.Executor = Executor{Identity{"ns", "run", "task", "1", "pod-1"}, "Failed", "OOMKilled"}
	for _, step := range []struct {
		snapshot Snapshot
		want     string
	}{{s, "consistent"}, {old, "unmatched_evidence"}, {s, "consistent"}} {
		if got := verdict(step.snapshot); got != step.want {
			t.Fatalf("got %s, want %s", got, step.want)
		}
	}
}
