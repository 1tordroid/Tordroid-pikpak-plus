"use client";

import { useState } from "react";
import axios from "axios";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Download, Folder, FileVideo, File as FileIcon, Play, Trash2 } from "lucide-react";
import { getApiUrl, getAuthHeaders } from "@/lib/api-utils";
import { apiErrorText } from "@/lib/api-error-text";
import { formatBytes } from "@/components/features/downloads/quota-utils";
import { VideoPlayerDialog } from "@/components/features/player/video-player-dialog";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

interface MyFileItem {
  id: string;
  name: string;
  kind: "folder" | "file";
  size: number;
  mime_type: string | null;
  created_time: string | null;
}

interface MyFilesPage {
  folder: string;
  is_root: boolean;
  items: MyFileItem[];
  next_page_token: string | null;
}

const api = () => axios.create({ baseURL: getApiUrl(), withCredentials: true, headers: getAuthHeaders() });

const errText = (err: unknown, fallback: string) =>
  axios.isAxiosError(err) ? apiErrorText(err.response?.status, err.response?.data, fallback) : fallback;

const isVideo = (item: MyFileItem) =>
  item.kind === "file" && (item.mime_type?.startsWith("video/") || /\.(mp4|mkv|avi|mov|webm|m4v|ts)$/i.test(item.name));

export function MyFiles() {
  const queryClient = useQueryClient();
  // Folders opened below the person's own folder, for the path line
  const [trail, setTrail] = useState<{ id: string; name: string }[]>([]);
  const [player, setPlayer] = useState<{ id: string; name: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const folderId = trail.at(-1)?.id;

  const { data, isLoading, error: loadError } = useQuery({
    queryKey: ["my-files", folderId ?? "root"],
    queryFn: async (): Promise<MyFilesPage> =>
      (await api().get("my-files", { params: folderId ? { folder: folderId } : {} })).data,
  });

  const handleDownload = async (item: MyFileItem) => {
    setError("");
    setBusyId(item.id);
    try {
      const res = await api().get(`file/${item.id}`);
      const url = res.data?.download_url;
      if (url) window.open(url, "_blank", "noopener");
      else setError("This file has no download link yet. Try again in a minute.");
    } catch (err) {
      setError(errText(err, "Could not get the download link."));
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (item: MyFileItem) => {
    const what = item.kind === "folder" ? "this folder and everything in it" : "this file";
    if (!confirm(`Delete ${what}?\n\n${item.name}\n\nIt goes to the PikPak trash.`)) return;
    setError("");
    setBusyId(item.id);
    try {
      await api().delete(`my-files/${item.id}`);
      await queryClient.invalidateQueries({ queryKey: ["my-files"] });
    } catch (err) {
      setError(errText(err, "Could not delete it."));
    } finally {
      setBusyId(null);
    }
  };

  const items = data?.items ?? [];

  return (
    <Card>
      <CardHeader className="space-y-2">
        <CardTitle className="text-lg">My Files</CardTitle>
        <p className="text-sm text-muted-foreground">
          Your own folder. Only you see it here, and only you can delete what is in it.
        </p>
        <nav aria-label="Folder path" className="flex flex-wrap items-center gap-1 text-sm">
          <button type="button" className="hover:underline font-medium" onClick={() => setTrail([])}>
            My Files
          </button>
          {trail.map((step, i) => (
            <span key={step.id} className="flex items-center gap-1">
              <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
              <button type="button" className="hover:underline" onClick={() => setTrail(trail.slice(0, i + 1))}>
                {step.name}
              </button>
            </span>
          ))}
        </nav>
      </CardHeader>
      <CardContent className="space-y-3">
        {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
        {loadError && <p className="text-sm text-destructive" role="alert">{errText(loadError, "Could not load your files.")}</p>}

        {isLoading ? (
          <div className="space-y-2">
            {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-12 w-full" />)}
          </div>
        ) : items.length === 0 && !loadError ? (
          <p className="py-10 text-center text-sm text-muted-foreground">
            {data?.is_root
              ? "Nothing here yet. Links you add on the Create tab download into this folder."
              : "This folder is empty."}
          </p>
        ) : (
          <ul className="divide-y divide-border/60 rounded-lg border border-border/60">
            {items.map((item) => {
              const Icon = item.kind === "folder" ? Folder : isVideo(item) ? FileVideo : FileIcon;
              return (
                <li key={item.id} className="flex items-center gap-3 px-3 py-2.5">
                  <Icon className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden="true" />
                  {item.kind === "folder" ? (
                    <button
                      type="button"
                      className="min-w-0 flex-1 truncate text-left text-sm font-medium hover:underline"
                      onClick={() => setTrail([...trail, { id: item.id, name: item.name }])}
                    >
                      {item.name}
                    </button>
                  ) : (
                    <span className="min-w-0 flex-1 truncate text-sm">{item.name}</span>
                  )}
                  {item.kind === "file" && (
                    <span className="hidden sm:block text-xs text-muted-foreground tabular-nums">{formatBytes(item.size)}</span>
                  )}
                  <div className="flex shrink-0 items-center gap-1">
                    {(item.kind === "folder" || isVideo(item)) && (
                      <Button variant="ghost" size="sm" onClick={() => setPlayer({ id: item.id, name: item.name })} aria-label={`Play ${item.name}`}>
                        <Play className="h-4 w-4" />
                      </Button>
                    )}
                    {item.kind === "file" && (
                      <Button variant="ghost" size="sm" disabled={busyId === item.id} onClick={() => handleDownload(item)} aria-label={`Download ${item.name}`}>
                        <Download className="h-4 w-4" />
                      </Button>
                    )}
                    <Button variant="ghost" size="sm" disabled={busyId === item.id} onClick={() => handleDelete(item)} aria-label={`Delete ${item.name}`}>
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
      <VideoPlayerDialog
        fileId={player?.id ?? null}
        title={player?.name ?? ""}
        open={player !== null}
        onOpenChange={(open) => !open && setPlayer(null)}
      />
    </Card>
  );
}
