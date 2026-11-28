import { ReactNode } from "react";
import { Header } from "@/components/layout/header";

export default function FAQLayout({ children }: { children: ReactNode }) {
  return (
    <>
      {/* Header renders its own <header>; this is only the top bar frame */}
      <div className="td-topbar">
        <div className="td-wrap">
          <Header plainBrand />
        </div>
      </div>
      {children}
    </>
  );
}
