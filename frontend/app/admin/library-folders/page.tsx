// /admin/library-folders

"use client";

import { AdminPageHeader } from "@/components/admin/AdminPageHeader";
import { LibraryFoldersSection } from "../LibraryFoldersSection";
import { PathMappingsSection } from "../PathMappingsSection";

export default function LibraryFoldersPage() {
  return (
    <>
      <AdminPageHeader title="Library folders" />
      <LibraryFoldersSection />
      <PathMappingsSection />
    </>
  );
}
