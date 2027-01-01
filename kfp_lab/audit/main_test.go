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
