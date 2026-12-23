# Job Applier Chrome Extension (Manifest V3)

Local-first clipper and assisted autofiller for **Greenhouse, Lever, Ashby, Workday, LinkedIn, Indeed, and Instahyre**.

## Install (30 seconds)
1. Open Chrome and visit `chrome://extensions`.
2. Turn on **Developer mode** (top-right toggle).
3. Click **Load unpacked** and select this `extension` folder:
   `C:\Users\Ashit\.gemini\antigravity\scratch\job-applier\extension`
4. Pin **Job Applier** to the toolbar.

## How to Use
- Make sure the local backend is running (`http://127.0.0.1:8000`).
- **Clip Job tab**: Open any posting on Greenhouse, Lever, Ashby, Workday, LinkedIn, Indeed, or Instahyre, review extracted Title/Company/Location/JD, and click **Save to Tracker**.
- **Autofill Form tab**: Open an application form and click **Autofill This Page**. Fields populated from your local Vault are highlighted in green so you can inspect them quickly.

## Safety
- Only uses `activeTab` and `scripting` permissions (no always-on background scraping).
- Never overwrites fields you already typed into.
- Never auto-submits or bypasses CAPTCHAs/logins. Attach your PDF resume and click Submit yourself.
