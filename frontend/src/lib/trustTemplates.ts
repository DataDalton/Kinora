import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

// A safety template with the label and description the backend gives it.
export interface TrustTemplateOption {
	value: string;
	label: string;
	description: string;
}

export interface TrustSite {
	key: string;
	name: string;
	tier: string;
	custom?: boolean;
	custom_tier?: string;
}

// An uploader category. The null key is the category of unverified uploads.
export interface UploaderCategory {
	key: string | null;
	name: string;
	description: string;
	trusted: boolean;
}

export interface TrustTemplates {
	templates: TrustTemplateOption[];
	default_for_new_profiles: string;
	// The template a profile without one is treated as.
	fallback_template: string;
	sources: TrustSite[];
	uploader_categories: UploaderCategory[];
}

export const TRUST_TEMPLATES_QUERY_KEY = ["safety-templates"];

// Templates, sites and uploader categories from GET /trusted-uploaders/templates.
export function useTrustTemplates(): TrustTemplates | undefined {
	const { data } = useQuery({
		queryKey: TRUST_TEMPLATES_QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/trusted-uploaders/templates");
			return response.data as TrustTemplates;
		},
	});
	return data;
}

// The label of a template, falling back to its key until the list has loaded.
export function templateLabel(
	trust: TrustTemplates | undefined,
	value: string,
): string {
	return trust?.templates.find((t) => t.value === value)?.label ?? value;
}

// The label of an uploader category, with null for unverified uploads.
export function categoryLabel(
	trust: TrustTemplates | undefined,
	key: string | null,
): string {
	const category = trust?.uploader_categories.find((c) => c.key === key);
	return category?.name ?? key ?? "";
}
