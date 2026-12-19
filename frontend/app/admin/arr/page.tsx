// /admin/arr

"use client";

import { AdminPageHeader } from "@/components/admin/AdminPageHeader";
import { ArrSection } from "../ArrSection";

export default function ArrPage() {
  return (
    <>
      <AdminPageHeader title="Radarr, Sonarr and Lidarr" />
      <ArrSection />
    </>
  );
}
