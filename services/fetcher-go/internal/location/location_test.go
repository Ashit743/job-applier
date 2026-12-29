package location

import "testing"

func TestLooksBengaluruNeighborhoodAndReview(t *testing.T) {
	if !LooksBengaluru("Whitefield, Bengaluru") {
		t.Fatal("expected Whitefield to count as Bengaluru")
	}
	if !LooksBengaluru("Electronic City") {
		t.Fatal("expected Electronic City neighborhood match")
	}
	if LooksBengaluru("Hyderabad, India") {
		t.Fatal("Hyderabad must not look like Bengaluru")
	}
	if !PendingReview("India") || !PendingReview("Karnataka, India") || !PendingReview("India Remote") {
		t.Fatal("expected India/Karnataka/India Remote pending review")
	}
	if PendingReview("Pune, Remote - India") || PendingReview("Hyderabad, India") {
		t.Fatal("non-BLR cities must not be pending review")
	}
	if !AcceptedOrReview("India Remote", "") {
		t.Fatal("default allow_remote_india should accept India Remote")
	}
	if AcceptedOrReview("India", "Remote across India.") {
		t.Fatal("bare India without BLR JD should be rejected")
	}
	if !AcceptedOrReview("India", "Hybrid out of Bangalore.") {
		t.Fatal("bare India with BLR JD should be accepted")
	}
	if InferFromURL("https://jobs.example/job/bengaluru/software-engineer") != "Bengaluru, India" {
		t.Fatal("expected URL inference to Bengaluru")
	}
	if InferFromURL("https://jobs.example/job/hyderabad/software-engineer-india") != "" {
		t.Fatal("Hyderabad URL must not infer Bengaluru or India")
	}
	if InferFromURL("https://jobs.example/job/hyderabad-bengaluru/software-engineer") != "Bengaluru, India" {
		t.Fatal("multi-city URL including Bengaluru must retain Bengaluru")
	}
	if InferFromURL("https://jobs.example/job/noida/backend-india") != "" || InferFromURL("https://jobs.example/job/gurugram/sde-india") != "" {
		t.Fatal("Noida and Gurugram URLs must not infer India")
	}
	if LooksBengaluru("sublr") || InferFromURL("https://jobs.example/job/sublr/software-engineer") != "" {
		t.Fatal("sublr must not match BLR word boundary")
	}
	if !LooksBengaluru("Pune, Bengaluru") || !AcceptedOrReview("Pune, Bengaluru", "") {
		t.Fatal("multi-city label including Bengaluru must be accepted")
	}
	if !PendingReview("India (Remote)") || !AcceptedOrReview("India (Remote)", "") {
		t.Fatal("India (Remote) must match pending review and default allow_remote_india")
	}
	if InferFromURL("https://jobs.example/job/india/software-engineer") != "India" {
		t.Fatal("bare India URL without non-BLR city should infer India")
	}
}
