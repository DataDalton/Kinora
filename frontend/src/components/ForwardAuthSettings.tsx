"use client";

import { useState } from "react";
import { Loader2, Shield, Plus, X, Info } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { SwitchTrack } from "@/components/settings/mesh/meshUtils";
import { apiErrorMessage } from "@/lib/apiError";

const ENABLED_KEY = "forward_auth_enabled";
const PROXIES_KEY = "forward_auth_trusted_proxies";
const ENABLED_QUERY_KEY = ["settings", ENABLED_KEY];
const PROXIES_QUERY_KEY = ["settings", PROXIES_KEY];

async function readSetting(key: string): Promise<string | null> {
	const response = await api.get(`/settings/${key}`);
	return response.data?.value ?? null;
}

function parseProxies(value: string | null): string[] {
	if (!value) return [];
	try {
		const parsed = JSON.parse(value);
		return Array.isArray(parsed) ? parsed.map(String) : [];
	} catch {
		return [];
	}
}

export default function ForwardAuthSettings() {
	const queryClient = useQueryClient();
	const [saving, setSaving] = useState(false);
	const [enabled, setEnabled] = useState(false);
	const [trustedProxies, setTrustedProxies] = useState<string[]>([]);
	const [newProxy, setNewProxy] = useState("");
	const [error, setError] = useState<string | null>(null);
	const [success, setSuccess] = useState(false);

	const { data: loadedEnabled, isPending: enabledLoading } =
		useQuery<boolean>({
			queryKey: ENABLED_QUERY_KEY,
			queryFn: async () =>
				(await readSetting(ENABLED_KEY))?.toLowerCase() === "true",
			retry: false,
		});

	const { data: loadedProxies, isPending: proxiesLoading } = useQuery<
		string[]
	>({
		queryKey: PROXIES_QUERY_KEY,
		queryFn: async () => parseProxies(await readSetting(PROXIES_KEY)),
		retry: false,
	});

	// Both values are edited before saving, so the loaded values seed local state.
	const [seenLoadedEnabled, setSeenLoadedEnabled] = useState(loadedEnabled);
	if (seenLoadedEnabled !== loadedEnabled) {
		setSeenLoadedEnabled(loadedEnabled);
		if (loadedEnabled !== undefined) {
			setEnabled(loadedEnabled);
		}
	}
	const [seenLoadedProxies, setSeenLoadedProxies] = useState(loadedProxies);
	if (seenLoadedProxies !== loadedProxies) {
		setSeenLoadedProxies(loadedProxies);
		if (loadedProxies) {
			setTrustedProxies(loadedProxies);
		}
	}

	const handleSave = async () => {
		try {
			setSaving(true);
			setError(null);

			await api.put(`/settings/${PROXIES_KEY}`, {
				value: JSON.stringify(trustedProxies),
			});
			await api.put(`/settings/${ENABLED_KEY}`, {
				value: enabled ? "true" : "false",
			});
			await Promise.all([
				queryClient.invalidateQueries({ queryKey: ENABLED_QUERY_KEY }),
				queryClient.invalidateQueries({ queryKey: PROXIES_QUERY_KEY }),
			]);

			setSuccess(true);
			setTimeout(() => setSuccess(false), 3000);
		} catch (err: any) {
			setError(apiErrorMessage(err, "Failed to save settings"));
		} finally {
			setSaving(false);
		}
	};

	const handleAddProxy = () => {
		if (!newProxy.trim()) return;

		if (trustedProxies.includes(newProxy.trim())) {
			setError("This IP/range is already in the list");
			return;
		}

		setTrustedProxies([...trustedProxies, newProxy.trim()]);
		setNewProxy("");
		setError(null);
	};

	const handleRemoveProxy = (index: number) => {
		setTrustedProxies(trustedProxies.filter((_, i) => i !== index));
	};

	if (enabledLoading || proxiesLoading) {
		return (
			<div className="bg-card border border-border rounded-lg p-6">
				<div className="flex items-center justify-center py-8">
					<Loader2 className="w-6 h-6 animate-spin text-primary" />
				</div>
			</div>
		);
	}

	return (
		<div className="bg-card border border-border rounded-lg p-6">
			<div className="flex items-center gap-3 mb-4">
				<div className="p-2 bg-primary/10 rounded-lg">
					<Shield className="w-5 h-5 text-primary" />
				</div>
				<div>
					<h2 className="text-xl font-bold text-foreground">
						Forward Auth Settings
					</h2>
					<p className="text-sm text-muted-foreground">
						Configure trusted proxy IPs for Authelia/Authentik
						forward authentication
					</p>
				</div>
			</div>

			<div className="mb-6 p-4 bg-blue-50 dark:bg-blue-950/30 border border-blue-200 dark:border-blue-900 rounded-lg">
				<div className="flex gap-2">
					<Info className="w-5 h-5 text-blue-600 dark:text-blue-400 flex-shrink-0 mt-0.5" />
					<div className="text-sm text-blue-900 dark:text-blue-100">
						<p className="font-semibold mb-1">
							How Forward Auth Works:
						</p>
						<p>
							When Authelia or Authentik is configured as a
							reverse proxy in front of Kinora, authentication
							headers are automatically forwarded. Kinora accepts
							these headers only while forward auth is turned on,
							and only from the proxy addresses listed below. With
							an empty list no proxy is trusted.
						</p>
					</div>
				</div>
			</div>

			{error && (
				<div className="mb-4 p-4 bg-destructive/10 border border-destructive/50 rounded-lg">
					<p className="text-sm text-destructive">{error}</p>
				</div>
			)}

			{success && (
				<div className="mb-4 p-4 bg-green-100 dark:bg-green-900/30 border border-green-500 rounded-lg">
					<p className="text-sm text-green-800 dark:text-green-200">
						Settings saved successfully!
					</p>
				</div>
			)}

			<div className="space-y-4">
				<button
					type="button"
					role="switch"
					aria-checked={enabled}
					onClick={() => setEnabled((value) => !value)}
					className="w-full flex items-center justify-between gap-4 p-3 bg-background border border-border rounded-lg cursor-pointer"
				>
					<span className="text-left">
						<span className="block text-sm font-medium">
							Sign in with forward auth headers
						</span>
						<span className="block text-xs text-muted-foreground">
							Users signed in at the proxy are signed in to Kinora
							as the same username
						</span>
					</span>
					<SwitchTrack checked={enabled} />
				</button>

				<div>
					<label className="block text-sm font-medium mb-2">
						Trusted Proxy IPs/Ranges
					</label>

					<div className="flex gap-2 mb-3">
						<input
							type="text"
							value={newProxy}
							onChange={(e) => setNewProxy(e.target.value)}
							onKeyDown={(e) =>
								e.key === "Enter" && handleAddProxy()
							}
							placeholder="e.g., 172.18.0.1 or 10.0.0.0/8"
							className="flex-1 min-w-0 px-4 py-2 border border-border bg-background text-foreground rounded-lg focus:ring-2 focus:ring-primary"
						/>
						<button
							onClick={handleAddProxy}
							className="px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition flex items-center gap-2 cursor-pointer"
						>
							<Plus className="w-4 h-4" />
							Add
						</button>
					</div>

					{trustedProxies.length > 0 ? (
						<div className="space-y-2">
							{trustedProxies.map((proxy, index) => (
								<div
									key={proxy}
									className="flex items-center justify-between p-3 bg-background border border-border rounded-lg"
								>
									<code className="text-sm font-mono">
										{proxy}
									</code>
									<button
										onClick={() => handleRemoveProxy(index)}
										aria-label={`Remove ${proxy}`}
										className="p-1 hover:bg-destructive/10 text-destructive rounded transition cursor-pointer"
									>
										<X className="w-4 h-4" />
									</button>
								</div>
							))}
						</div>
					) : (
						<div className="p-4 bg-muted/30 border border-border rounded-lg text-center">
							<p className="text-sm text-muted-foreground">
								No trusted proxies. Forward auth headers are
								refused from every address.
							</p>
						</div>
					)}
				</div>

				<div className="flex gap-3 pt-4">
					<button
						onClick={handleSave}
						disabled={saving}
						className={cn(
							"px-6 py-2 bg-primary text-primary-foreground rounded-lg transition",
							"hover:opacity-90 disabled:opacity-50 cursor-pointer disabled:cursor-not-allowed",
						)}
					>
						{saving ? (
							<>
								<Loader2 className="w-4 h-4 animate-spin inline mr-2" />
								Saving...
							</>
						) : (
							"Save Settings"
						)}
					</button>
				</div>
			</div>

			<div className="mt-6 p-4 bg-muted/30 border border-border rounded-lg">
				<p className="text-xs text-muted-foreground">
					<strong>Security Note:</strong> Only add the address of the
					reverse proxy that runs the forward auth check. Any host in
					this list can sign in as any user by sending the headers. On
					Docker every container on the network shares the same
					private range, so list the proxy container&apos;s own
					address.
				</p>
			</div>
		</div>
	);
}
