import type { Metadata } from "next";
import { headers } from "next/headers";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  CardDescription,
} from "@/components/ui/card";
import { Header } from "@/components/layout/header";
import { Footer } from "@/components/layout/footer";
import { DisclaimerModal } from "@/components/disclaimer-modal";
import { AuthRedirect } from "@/components/auth/auth-redirect";
import { MaintenanceBanner } from "@/components/maintenance-banner";
import {
  ShieldCheck,
  Download,
  Share2,
  FolderSync,
  Trash2,
  BarChart3,
  ArrowRight,
  ExternalLink,
  Search,
  Wrench,
} from "lucide-react";

/**
 * Homepage metadata
 *
 * Tordroid Plus is a private family site: the homepage inherits the
 * noindex/nofollow robots policy from the root layout (and robots.txt
 * disallows everything), so no canonical link, index directives or
 * structured data are published. The homepage still answers 200 OK with a
 * maintenance banner while the backend is down.
 */
const description =
  "Tordroid Plus is a private family portal for streaming and downloading from the shared PikPak storage over WebDAV.";

export const metadata: Metadata = {
  title: { absolute: "Tordroid Plus" },
  description,
  openGraph: {
    title: "Tordroid Plus",
    description,
    siteName: "Tordroid Plus",
    type: "website",
  },
};

export default async function Home() {
  const headersList = await headers();
  // Strictly driven by server down status passed from proxy health check
  const isMaintenanceMode = headersList.get("x-maintenance-mode") === "active";

  return (
    <div className="min-h-screen flex flex-col items-center bg-background text-foreground overflow-x-hidden w-full selection:bg-primary/20">
      {/* Client Island: Automatically redirects authenticated users to /dashboard (when not in maintenance) */}
      {!isMaintenanceMode && <AuthRedirect to="/dashboard" />}

      <Header isMaintenance={isMaintenanceMode} />

      <main className="w-full max-w-5xl px-4 py-8 md:py-16 flex flex-col items-center">
        {/* Maintenance Banner: shown while the backend is down; the page stays 200 OK */}
        {isMaintenanceMode && <MaintenanceBanner />}

        {/* Hero */}
        <section className="text-center max-w-3xl mx-auto flex flex-col items-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1 mb-5 rounded-full border border-primary/25 bg-primary/10 text-primary text-xs sm:text-sm font-medium shadow-xs">
            <span className="inline-block w-1.5 h-1.5 rounded-full bg-primary animate-pulse" />
            <span>Private family portal</span>
          </div>

          <h1 className="text-3xl sm:text-4xl md:text-5xl font-extrabold tracking-tight text-balance bg-linear-to-b from-foreground via-foreground to-foreground/80 bg-clip-text">
            The family&apos;s shared PikPak, in one place
          </h1>

          <p className="mt-4 text-base sm:text-lg text-muted-foreground leading-relaxed text-balance">
            Tordroid Plus is our private portal for the shared PikPak Premium
            storage. Sign in to add downloads, watch finished videos in the
            browser or VLC, make share links and get a read-only WebDAV login
            for your apps.
          </p>

          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            {isMaintenanceMode ? (
              <>
                <Link href="/maintenance">
                  <Button
                    size="lg"
                    className="gap-2 text-base px-6 h-11 bg-amber-500 hover:bg-amber-600 text-white shadow-md shadow-amber-500/25 transition-all"
                  >
                    <Wrench className="h-4 w-4" />
                    <span>Maintenance Status</span>
                  </Button>
                </Link>
                <Link href="/faq">
                  <Button
                    size="lg"
                    variant="outline"
                    className="text-base px-6 h-11 border-border/80 hover:bg-muted/60 transition-all"
                  >
                    <span>Read FAQ</span>
                  </Button>
                </Link>
              </>
            ) : (
              <>
                <Link href="/login">
                  <Button
                    size="lg"
                    className="gap-2 text-base px-6 h-11 shadow-md shadow-primary/25 hover:shadow-lg hover:shadow-primary/30 transition-all"
                  >
                    <span>Get Started</span>
                    <ArrowRight className="h-4 w-4" />
                  </Button>
                </Link>
                <Link href="/register">
                  <Button
                    size="lg"
                    variant="outline"
                    className="text-base px-6 h-11 border-border/80 hover:bg-muted/60 transition-all"
                  >
                    <span>Sign Up</span>
                  </Button>
                </Link>
              </>
            )}
            <Button
              size="lg"
              variant="outline"
              asChild
              className="text-base px-5 h-11 border-border/80 hover:bg-muted/60 transition-all gap-2"
            >
              <a
                href="https://jackett.pikpak-plus.com"
                target="_blank"
                rel="noopener noreferrer"
              >
                <Search className="h-4 w-4" />
                <span>Search Torrents</span>
                <ExternalLink className="h-3.5 w-3.5 opacity-60" />
              </a>
            </Button>
            <Link href="/statistics">
              <Button
                size="lg"
                variant="ghost"
                className="text-base px-4 h-11 text-muted-foreground hover:text-foreground gap-1.5 transition-all"
              >
                <BarChart3 className="h-4 w-4" />
                <span>Statistics</span>
              </Button>
            </Link>
          </div>
        </section>

        {/* What family members can do */}
        <section className="w-full mt-14 md:mt-20">
          <div className="text-center mb-8">
            <h2 className="text-xl sm:text-2xl font-bold tracking-tight">
              What you can do
            </h2>
            <p className="text-xs sm:text-sm text-muted-foreground mt-1">
              Everything family members can do after signing in.
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            <Card className="border border-border/60 bg-card/60 backdrop-blur-sm transition-all duration-300 hover:shadow-md hover:border-primary/40 hover:-translate-y-0.5">
              <CardHeader className="pb-2">
                <div className="h-10 w-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-2 ring-1 ring-primary/20">
                  <ShieldCheck className="h-5 w-5" />
                </div>
                <CardTitle className="text-base font-semibold">
                  Family Sign-in
                </CardTitle>
              </CardHeader>
              <CardContent>
                <CardDescription className="text-xs sm:text-sm leading-relaxed text-muted-foreground">
                  Invite-only accounts. The PikPak password stays on the server
                  and is never shown to family members.
                </CardDescription>
              </CardContent>
            </Card>

            <Card className="border border-border/60 bg-card/60 backdrop-blur-sm transition-all duration-300 hover:shadow-md hover:border-primary/40 hover:-translate-y-0.5">
              <CardHeader className="pb-2">
                <div className="h-10 w-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-2 ring-1 ring-primary/20">
                  <Download className="h-5 w-5" />
                </div>
                <CardTitle className="text-base font-semibold">
                  Downloads
                </CardTitle>
              </CardHeader>
              <CardContent>
                <CardDescription className="text-xs sm:text-sm leading-relaxed text-muted-foreground">
                  Add magnet and eD2k links to the shared account and follow
                  their progress.
                </CardDescription>
              </CardContent>
            </Card>

            <Card className="border border-border/60 bg-card/60 backdrop-blur-sm transition-all duration-300 hover:shadow-md hover:border-primary/40 hover:-translate-y-0.5">
              <CardHeader className="pb-2">
                <div className="h-10 w-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-2 ring-1 ring-primary/20">
                  <Share2 className="h-5 w-5" />
                </div>
                <CardTitle className="text-base font-semibold">
                  Watch &amp; Share
                </CardTitle>
              </CardHeader>
              <CardContent>
                <CardDescription className="text-xs sm:text-sm leading-relaxed text-muted-foreground">
                  Play finished videos in the browser or VLC, and make one share
                  link per file for the whole family.
                </CardDescription>
              </CardContent>
            </Card>

            <Card className="border border-border/60 bg-card/60 backdrop-blur-sm transition-all duration-300 hover:shadow-md hover:border-primary/40 hover:-translate-y-0.5">
              <CardHeader className="pb-2">
                <div className="h-10 w-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-2 ring-1 ring-primary/20">
                  <FolderSync className="h-5 w-5" />
                </div>
                <CardTitle className="text-base font-semibold">
                  Read-only WebDAV
                </CardTitle>
              </CardHeader>
              <CardContent>
                <CardDescription className="text-xs sm:text-sm leading-relaxed text-muted-foreground">
                  Fresh WebDAV logins for VLC, Infuse, Solid Explorer and other
                  apps. Nothing can be deleted by accident.
                </CardDescription>
              </CardContent>
            </Card>

            <Card className="border border-border/60 bg-card/60 backdrop-blur-sm transition-all duration-300 hover:shadow-md hover:border-primary/40 hover:-translate-y-0.5">
              <CardHeader className="pb-2">
                <div className="h-10 w-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-2 ring-1 ring-primary/20">
                  <Trash2 className="h-5 w-5" />
                </div>
                <CardTitle className="text-base font-semibold">
                  Auto Cleanup
                </CardTitle>
              </CardHeader>
              <CardContent>
                <CardDescription className="text-xs sm:text-sm leading-relaxed text-muted-foreground">
                  Automated task cleanup after 24 hours to maintain account
                  hygiene and storage health.
                </CardDescription>
              </CardContent>
            </Card>

            <Card className="border border-border/60 bg-card/60 backdrop-blur-sm transition-all duration-300 hover:shadow-md hover:border-primary/40 hover:-translate-y-0.5">
              <CardHeader className="pb-2">
                <div className="h-10 w-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-2 ring-1 ring-primary/20">
                  <BarChart3 className="h-5 w-5" />
                </div>
                <CardTitle className="text-base font-semibold">
                  Quota Monitoring
                </CardTitle>
              </CardHeader>
              <CardContent>
                <CardDescription className="text-xs sm:text-sm leading-relaxed text-muted-foreground">
                  Real-time tracking of personal storage and bandwidth usage,
                  with historical statistics charts.
                </CardDescription>
              </CardContent>
            </Card>
          </div>
        </section>

        {/* Quick links */}
        <section className="w-full mt-12 pt-8 border-t border-border/50 flex flex-wrap items-center justify-between gap-4 text-xs sm:text-sm text-muted-foreground">
          <p>
            Tordroid Plus is private and for family only. Built on the
            open-source PikPak Plus project (GPL-3.0).
          </p>
          <div className="flex items-center gap-4">
            <a
              href="https://jackett.pikpak-plus.com"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-primary transition-colors inline-flex items-center gap-1 font-medium"
            >
              Search Torrents <ExternalLink className="h-3 w-3" />
            </a>
            <Link
              href="/faq"
              className="hover:text-primary transition-colors font-medium"
            >
              FAQ
            </Link>
          </div>
        </section>
      </main>

      <Footer />
      <DisclaimerModal />
    </div>
  );
}
