import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

// Username and password length limits from GET /auth/account-rules, the values the backend validates with.
export interface AccountRules {
	usernameMinLength: number;
	usernameMaxLength: number;
	passwordMinLength: number;
	passwordMaxLength: number;
}

// Public endpoint, so the register page can read it before an account exists.
export function useAccountRules(): AccountRules | undefined {
	const { data } = useQuery<AccountRules>({
		queryKey: ["auth", "account-rules"],
		queryFn: async () => (await api.get("/auth/account-rules")).data,
		staleTime: Infinity,
	});
	return data;
}
