import { InspectionPage } from "./inspection/InspectionPage";
import { Navigate, Route, Routes } from "react-router-dom";

import { RootLayout } from "./layout/RootLayout";
import { NotFoundPage } from "./routes/NotFoundPage";
import { OverviewPage } from "./routes/OverviewPage";
import { PlanningPage } from "./planning/PlanningPage";
import { DemoLabPage } from "./routes/DemoLabPage";
import { SystemViewPage } from "./routes/SystemViewPage";
import { ApprovalsPage } from "./routes/ApprovalsPage";
import { InvestigationPage } from "./investigation/InvestigationPage";
import { DiagnosticsPage } from "./routes/DiagnosticsPage";
import { WorkflowProgressPage } from "./workflow/WorkflowProgressPage";

export function App() {
  return (
    <Routes>
      <Route element={<RootLayout />}>
        <Route index element={<Navigate to="/overview" replace />} />
        <Route path="overview" element={<OverviewPage />} />
        <Route path="inspection" element={<InspectionPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="planning" element={<PlanningPage />} />
        <Route path="demo-lab" element={<DemoLabPage />} />
        <Route path="system" element={<SystemViewPage />} />
        <Route path="investigation" element={<InvestigationPage />} />
        <Route path="diagnostics" element={<DiagnosticsPage />} />
        <Route path="workflow-progress" element={<WorkflowProgressPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
