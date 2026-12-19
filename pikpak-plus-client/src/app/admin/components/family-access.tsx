"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import { format } from "date-fns";
import { Copy, Check, Ban } from "lucide-react";
import { InviteCode } from "@/types/api";
import {
  getInviteCodes,
  createInviteCode,
  revokeInviteCode,
} from "@/lib/admin-client";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

function codeStatus(code: InviteCode): { text: string; usable: boolean } {
  if (code.revoked) return { text: "Revoked", usable: false };
  if (code.uses >= code.max_uses) return { text: "Used up", usable: false };
  if (code.expires_at && new Date(code.expires_at) <= new Date())
    return { text: "Lapsed", usable: false };
  return { text: "Ready", usable: true };
}

export function FamilyAccess() {
  const queryClient = useQueryClient();
  const [label, setLabel] = useState("");
  const [accessDays, setAccessDays] = useState("30");
  const [maxUses, setMaxUses] = useState("1");
  const [validDays, setValidDays] = useState("7");
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [copied, setCopied] = useState<number | null>(null);

  const codesQuery = useQuery({
    queryKey: ["admin", "invite-codes"],
    queryFn: getInviteCodes,
  });

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setCreating(true);
    try {
      const code = await createInviteCode({
        access_days: Number(accessDays),
        max_uses: Number(maxUses),
        valid_days: validDays.trim() === "" ? null : Number(validDays),
        label: label.trim() || undefined,
      });
      setLabel("");
      await queryClient.invalidateQueries({ queryKey: ["admin", "invite-codes"] });
      await copyCode(code);
    } catch (err: unknown) {
      setError(
        axios.isAxiosError(err) && err.response?.data?.message
          ? String(err.response.data.message)
          : "Could not create the code.",
      );
    } finally {
      setCreating(false);
    }
  };

  const copyCode = async (code: InviteCode) => {
    try {
      await navigator.clipboard.writeText(code.code);
      setCopied(code.id);
      setTimeout(() => setCopied(null), 2000);
    } catch {
      // Clipboard can be blocked; the code is still shown in the table
    }
  };

  const handleRevoke = async (code: InviteCode) => {
    if (!confirm(`Revoke ${code.code}? People who already joined keep their access.`)) return;
    await revokeInviteCode(code.id);
    queryClient.invalidateQueries({ queryKey: ["admin", "invite-codes"] });
  };

  const codes = codesQuery.data ?? [];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">New invite code</CardTitle>
          <p className="text-sm text-muted-foreground">
            Each person who signs up with the code gets the days of access you set.
            When their access ends, they enter a new code on the sign-in page.
          </p>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleCreate} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4 items-end">
            <div className="space-y-2">
              <label htmlFor="fa-label" className="text-sm font-medium">Note (optional)</label>
              <Input id="fa-label" value={label} maxLength={60} placeholder="For example: Mummy" onChange={(e) => setLabel(e.target.value)} />
            </div>
            <div className="space-y-2">
              <label htmlFor="fa-days" className="text-sm font-medium">Days of access</label>
              <Input id="fa-days" type="number" min={1} max={3650} required value={accessDays} onChange={(e) => setAccessDays(e.target.value)} />
            </div>
            <div className="space-y-2">
              <label htmlFor="fa-uses" className="text-sm font-medium">How many people</label>
              <Input id="fa-uses" type="number" min={1} max={100} required value={maxUses} onChange={(e) => setMaxUses(e.target.value)} />
            </div>
            <div className="space-y-2">
              <label htmlFor="fa-valid" className="text-sm font-medium">Code works for (days)</label>
              <Input id="fa-valid" type="number" min={1} max={365} placeholder="Leave empty for no end" value={validDays} onChange={(e) => setValidDays(e.target.value)} />
            </div>
            {error && <p className="text-sm text-destructive sm:col-span-2 lg:col-span-4">{error}</p>}
            <div className="sm:col-span-2 lg:col-span-4">
              <Button type="submit" disabled={creating}>
                {creating ? "Creating..." : "Create and copy code"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <div className="rounded-xl border border-border/60 overflow-hidden">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Code</TableHead>
              <TableHead>Note</TableHead>
              <TableHead>Access</TableHead>
              <TableHead>Used</TableHead>
              <TableHead>Code works until</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {codesQuery.isLoading ? (
              [0, 1, 2].map((i) => (
                <TableRow key={i}>
                  <TableCell colSpan={7}><Skeleton className="h-5 w-full" /></TableCell>
                </TableRow>
              ))
            ) : codes.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7} className="h-24 text-center text-muted-foreground">
                  No invite codes yet. Create one above.
                </TableCell>
              </TableRow>
            ) : (
              codes.map((code) => {
                const status = codeStatus(code);
                return (
                  <TableRow key={code.id}>
                    <TableCell className="font-mono text-sm">{code.code}</TableCell>
                    <TableCell className="text-sm text-muted-foreground">{code.label || "-"}</TableCell>
                    <TableCell className="text-sm">{code.access_days} days</TableCell>
                    <TableCell className="text-sm">{code.uses} of {code.max_uses}</TableCell>
                    <TableCell className="text-sm text-muted-foreground">
                      {code.expires_at ? format(new Date(code.expires_at), "MMM d, yyyy") : "No end"}
                    </TableCell>
                    <TableCell>
                      <Badge variant={status.usable ? "secondary" : "outline"}>{status.text}</Badge>
                    </TableCell>
                    <TableCell className="text-right space-x-1">
                      <Button variant="ghost" size="sm" onClick={() => copyCode(code)} aria-label={`Copy ${code.code}`}>
                        {copied === code.id ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                      </Button>
                      {status.usable && (
                        <Button variant="ghost" size="sm" onClick={() => handleRevoke(code)} aria-label={`Revoke ${code.code}`}>
                          <Ban className="h-4 w-4" />
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
