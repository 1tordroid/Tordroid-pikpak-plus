import { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Terms",
  description: "The rules for using Tordroid Plus.",
};

const sections = [
  {
    title: "Family only",
    body: "Tordroid Plus is for Tordroid's family. You can join only with an invite code, and your access lasts for the number of days that code gives. When it ends, ask for a new code.",
  },
  {
    title: "Keep your login to yourself",
    body: "Do not share your Tordroid Plus account, the invite code, or the WebDAV logins with anyone outside the family. Shared storage and daily download traffic are limited, and sharing can get the whole family's access stopped.",
  },
  {
    title: "What you add",
    body: "You are responsible for the links you add and the files you download or share. Only add content you have the right to use. Do not add anything illegal.",
  },
  {
    title: "No guarantees",
    body: "The portal is run on free and low-cost services. It may be slow, go offline, or lose features without notice, and files in the shared storage can be removed. Keep your own copies of anything important.",
  },
  {
    title: "Ending access",
    body: "Tordroid can shorten, end or block any account at any time, for example if these rules are broken.",
  },
  {
    title: "Open source",
    body: "Tordroid Plus is built on the open-source PikPak Plus project and is shared under the GNU General Public License v3.0.",
  },
];

export default function TermsPage() {
  return (
    <main className="td-page">
      <div className="td-wrap">
        <div className="td-hero">
          <h1 className="td-h1">Terms</h1>
          <p className="td-lead">Last updated 19 December 2026</p>
        </div>
        {sections.map((s) => (
          <section key={s.title} className="mb-6">
            <h2 className="td-acc-q mb-2">{s.title}</h2>
            <p className="td-acc-body">{s.body}</p>
          </section>
        ))}
        <p className="td-meta">
          See also the <Link href="/privacy" className="td-link">Privacy</Link> page.
        </p>
      </div>
    </main>
  );
}
