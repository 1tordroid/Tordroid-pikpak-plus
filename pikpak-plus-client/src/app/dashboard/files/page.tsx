import type { Metadata } from "next";
import { MyFiles } from "@/components/features/my-files/my-files";
import { ErrorBoundary } from "@/components/ui/error-boundary";

export const metadata: Metadata = {
  title: "My Files",
  description: "Your own folder in the family storage.",
};

export default function FilesPage() {
  return (
    <div className="w-full max-w-full">
      <ErrorBoundary title="Failed to load My Files">
        <MyFiles />
      </ErrorBoundary>
    </div>
  );
}
