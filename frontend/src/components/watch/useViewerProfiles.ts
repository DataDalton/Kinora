"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	ACTIVE_PROFILE_QUERY_KEY,
	getActiveProfile,
	getProfiles,
	PROFILES_QUERY_KEY,
	readProfileChosen,
	rememberProfileChosen,
	selectProfile,
} from "@/lib/api/watch";

export function useViewerProfiles(enabled = true) {
	return useQuery({
		queryKey: PROFILES_QUERY_KEY,
		queryFn: getProfiles,
		enabled,
		staleTime: 60_000,
	});
}

export function useActiveProfile(enabled = true) {
	return useQuery({
		queryKey: ACTIVE_PROFILE_QUERY_KEY,
		queryFn: getActiveProfile,
		enabled,
		staleTime: 60_000,
		retry: false,
	});
}

// Whether the picker has to ask who is watching. It asks when the account has more
// than one profile and this session has not chosen one yet.
export function useNeedsProfileChoice(): {
	loading: boolean;
	needsChoice: boolean;
} {
	const profiles = useViewerProfiles();
	const active = useActiveProfile();
	if (profiles.isPending || active.isPending)
		return { loading: true, needsChoice: false };
	const list = profiles.data ?? [];
	if (list.length <= 1) return { loading: false, needsChoice: false };
	const chosen = active.data?.chosen ?? readProfileChosen();
	return { loading: false, needsChoice: !chosen };
}

// Sets the profile on the session, then reloads every query, since progress, rows and
// content filters all depend on the active profile.
export function useSelectProfile() {
	const queryClient = useQueryClient();
	return useMutation({
		meta: { inlineError: true },
		mutationFn: ({ id, pin }: { id: number; pin?: string }) =>
			selectProfile(id, pin),
		onSuccess: (_result, { id }) => {
			rememberProfileChosen(id);
			queryClient.invalidateQueries();
		},
	});
}
