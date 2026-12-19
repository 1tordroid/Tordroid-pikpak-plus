import { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Privacy",
  description: "What Tordroid Plus stores and who it is shared with.",
};

const sections = [
  {
    title: "Who runs this",
    body: "Tordroid Plus is a private portal that Tordroid runs for family members. It is not a public service and is not connected to PikPak the company.",
  },
  {
    title: "What we store",
    body: "Your email address, your password in hashed form (we cannot read it), when your account was made, when your access ends, and whether it is blocked. We also keep a list of the links you add and the files you share, with each file's name, type, size and preview images, so you can see your activity. The admin can see this list.",
  },
  {
    title: "What your browser keeps",
    body: "A sign-in cookie, so you stay signed in, and a note that you accepted the disclaimer. There are no advertising or tracking cookies.",
  },
  {
    title: "Who else gets data",
    body: "Links you add are sent to PikPak, which downloads and stores the files and serves them when you watch or download. Each link is also sent to whatslink.info to look up the file's name, size and previews. The website reaches you through Cloudflare, runs on an Oracle Cloud server, and keeps its database on Supabase. The sign-in and sign-up pages use Cloudflare Turnstile, a check that tells people from bots; Cloudflare receives the check data from those pages. We do not sell data and there are no ads or analytics tools.",
  },
  {
    title: "WebDAV logins",
    body: "The WebDAV usernames and passwords shown in the portal are read-only logins for the shared storage. They change automatically and are only shown to signed-in family members. A WebDAV login can see the whole shared storage, including other family members' folders, but cannot change or delete anything.",
  },
  {
    title: "Your folder",
    body: "Links you add download into your own folder in the shared storage. In the portal, My Files shows only your folder, and only you can delete what is in it. Deleted files go to the storage's trash. Files stay until you delete them; there is no automatic clean-up.",
  },
  {
    title: "Removing your data",
    body: "Ask Tordroid to delete your account. Your account and its activity list are then removed from the database. Files already saved in the shared PikPak storage are managed there separately.",
  },
];

export default function PrivacyPage() {
  return (
    <main className="td-page">
      <div className="td-wrap">
        <div className="td-hero">
          <h1 className="td-h1">Privacy</h1>
          <p className="td-lead">Last updated 19 December 2026</p>
        </div>
        {sections.map((s) => (
          <section key={s.title} className="mb-6">
            <h2 className="td-acc-q mb-2">{s.title}</h2>
            <p className="td-acc-body">{s.body}</p>
          </section>
        ))}
        <p className="td-meta">
          See also the <Link href="/terms" className="td-link">Terms</Link>.
        </p>
      </div>
    </main>
  );
}
