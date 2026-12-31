// Package location mirrors backend/app/services/scoring.py Bengaluru / review-location rules
// used by the Go fetcher before Python apply re-filters.
package location

import (
	"regexp"
	"strings"
)

var (
	blrNameRe = regexp.MustCompile(`(?i)(bengaluru|bangalore|\bblr\b)`)
	neighborhoodRe = regexp.MustCompile(`(?i)\b(electronic city|whitefield|marathahalli|bellandur|manyata|koramangala|hsr layout|hsr|indiranagar|jayanagar|jp nagar|hebbal|yelahanka|kr puram|mahadevapura|sarjapur|brookefield|kadubeesanahalli|cv raman nagar|domlur|btm layout|banashankari)\b`)
	nonBlrCityRe = regexp.MustCompile(`(?i)\b(hyderabad|hyd|pune|chennai|mumbai|bombay|gurugram|gurgaon|noida|delhi|new delhi|ncr|kolkata|calcutta|ahmedabad|jaipur|kochi|cochin|thiruvananthapuram|trivandrum|indore|coimbatore|nagpur|chandigarh|bhopal|lucknow)\b`)
	foreignWhitefieldRe = regexp.MustCompile(`(?i)\b(?:uk|united kingdom|england|scotland|manchester|bury|london|usa|united states|us|new hampshire|nh|maine|me|oklahoma|ok|canada|australia)\b`)
	indiaContextRe = regexp.MustCompile(`(?i)\b(?:india|karnataka|bengaluru|bangalore|blr)\b`)
	indiaWordRe = regexp.MustCompile(`(?i)(?:^|[^a-z])india(?:[^a-z]|$)`)
	reviewRe = regexp.MustCompile(`(?i)(?:^\s*india\s*$|\bkarnataka\b|\bindia\s*[-–/(),]?\s*remote\b|\bremote\s*[-–/(),]?\s*india\b|\bindia\s*\(\s*remote\s*\)|\bremote\s*\(\s*india\s*\))`)
	remoteIndiaRe = regexp.MustCompile(`(?i)(?:\bindia\s*[-–/(),]?\s*remote\b|\bremote\s*[-–/(),]?\s*india\b|\bindia\s*\(\s*remote\s*\)|\bremote\s*\(\s*india\s*\))`)
)

// LooksBengaluru reports a Bengaluru / Bangalore / BLR or known BLR neighborhood label,
// excluding foreign Whitefield matches (UK/US/CA/AU) lacking India context.
func LooksBengaluru(s string) bool {
	low := strings.ToLower(strings.TrimSpace(s))
	if low == "" {
		return false
	}
	if blrNameRe.MatchString(low) {
		return true
	}
	m := neighborhoodRe.FindStringSubmatch(low)
	if len(m) == 0 {
		return false
	}
	if m[1] == "whitefield" && foreignWhitefieldRe.MatchString(low) && !indiaContextRe.MatchString(low) {
		return false
	}
	return true
}

// PendingReview is true for India / Karnataka / India-Remote labels without a non-BLR city.
func PendingReview(location string) bool {
	loc := strings.ToLower(strings.TrimSpace(location))
	if loc == "" || LooksBengaluru(loc) {
		return false
	}
	if nonBlrCityRe.MatchString(loc) {
		return false
	}
	return reviewRe.MatchString(loc)
}

// AcceptedOrReview mirrors Python scoring.py evaluate_location_match with an explicit
// PersonalConfig(allow_remote_india=True) (the app_config.py default). Note that Python's
// is_review_location with cfg=None still requires a Bengaluru mention in the JD for
// India-Remote labels; Go accepts explicit India-Remote here as a coarse pre-filter.
func AcceptedOrReview(location, jd string) bool {
	if LooksBengaluru(location) {
		return true
	}
	if !PendingReview(location) {
		return false
	}
	loc := strings.ToLower(strings.TrimSpace(location))
	if remoteIndiaRe.MatchString(loc) {
		return true
	}
	return LooksBengaluru(jd)
}

// InferFromURL returns a coarse location label from a career URL when JSON-LD omits one.
// Bengaluru matches are checked first so multi-city URLs (e.g. hyderabad-bengaluru) are retained.
func InferFromURL(u string) string {
	low := strings.ToLower(u)
	if blrNameRe.MatchString(low) {
		return "Bengaluru, India"
	}
	if nonBlrCityRe.MatchString(low) {
		return ""
	}
	if indiaWordRe.MatchString(low) {
		return "India"
	}
	return ""
}
