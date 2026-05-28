# Visions Talents — Frontend Source

## What is in this folder

The React component source files are in the main frontend zip (`visions_frontend_complete.zip`
and `visions_v2_complete.zip`). Copy them here when the agency sets up the React build.

## File locations

```
frontend/
  public/
    index.html          ← The standalone HTML app (works without a server)
  src/
    App.jsx             ← Main router and auth context  (from visions_frontend_complete.zip)
    EmployerOnboarding.jsx  ← Phase 1 wizard
    PayrollWizard.jsx       ← Phase 3 calculation
    EmployeeModal.jsx       ← Add/edit employee modal   (from visions_v2_complete.zip)
    TerminationModal.jsx    ← Termination flow
    NotificationCenter.jsx  ← Bell, panel, monthly review modal
    ProfileView.jsx         ← Profile read-only + edit
    main.jsx                ← Entry point
    styles.css              ← Extracted from index.html
```

## To run the React version

```bash
npm install
npm run dev          # Development server on port 3000
npm run build        # Production build → dist/
```

## To use the standalone HTML version (no build needed)

Open `public/index.html` directly in Chrome. No server required.
All features work including payroll calculation, analytics, and modals.
