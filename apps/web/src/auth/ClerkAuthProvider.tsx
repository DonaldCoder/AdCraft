import { createContext, useContext, useMemo, type ReactNode } from "react";
import { ClerkProvider, useClerk, useUser } from "@clerk/react";
import { publishableKeyFromHost } from "@clerk/react/internal";
import { dark } from "@clerk/themes";
import { useNavigate } from "react-router-dom";

// REQUIRED — copy verbatim. Resolves the key from window.location.hostname so the
// same build serves multiple Clerk custom domains.
const clerkPubKey = typeof window !== "undefined"
  ? publishableKeyFromHost(
      window.location.hostname,
      import.meta.env.VITE_CLERK_PUBLISHABLE_KEY,
    )
  : "";

// REQUIRED — copy verbatim. Empty in dev (Clerk hits dev FAPI directly), auto-set in prod.
const clerkProxyUrl = import.meta.env.VITE_CLERK_PROXY_URL;

export const appBasePath = (import.meta.env.BASE_URL ?? "/").replace(/\/$/, "");

export function isClerkEnabled(): boolean {
  return Boolean(clerkPubKey);
}

export interface AppAuthUser {
  id: string;
  email: string | null;
  displayName: string;
  avatarUrl: string | null;
}

export interface AppAuthContextValue {
  enabled: boolean;
  isLoaded: boolean;
  isSignedIn: boolean;
  user: AppAuthUser | null;
  signOut: () => Promise<void>;
}

const defaultAuthContext: AppAuthContextValue = {
  enabled: false,
  isLoaded: true,
  isSignedIn: true,
  user: null,
  signOut: async () => undefined,
};

const AppAuthContext = createContext<AppAuthContextValue>(defaultAuthContext);

export function useAppAuth(): AppAuthContextValue {
  return useContext(AppAuthContext);
}

function stripBase(path: string): string {
  return appBasePath && path.startsWith(appBasePath)
    ? path.slice(appBasePath.length) || "/"
    : path;
}

function ClerkAuthBridge({ children }: { children: ReactNode }) {
  const { isLoaded, isSignedIn, user } = useUser();
  const { signOut } = useClerk();

  const value = useMemo<AppAuthContextValue>(() => {
    const email = user?.primaryEmailAddress?.emailAddress ?? user?.emailAddresses?.[0]?.emailAddress ?? null;
    const displayName = user?.fullName || user?.username || email || user?.id || "";
    return {
      enabled: true,
      isLoaded,
      isSignedIn: Boolean(isSignedIn),
      user: user
        ? {
            id: user.id,
            email,
            displayName,
            avatarUrl: user.imageUrl ?? null,
          }
        : null,
      signOut: async () => {
        await signOut({ redirectUrl: appBasePath || "/" });
      },
    };
  }, [isLoaded, isSignedIn, signOut, user]);

  return <AppAuthContext.Provider value={value}>{children}</AppAuthContext.Provider>;
}

export function ClerkAuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();

  const appearance = useMemo(() => {
    const origin = typeof window !== "undefined" ? window.location.origin : "";
    return {
      theme: dark,
      options: {
        logoPlacement: "inside" as const,
        logoLinkUrl: appBasePath || "/",
        logoImageUrl: origin ? `${origin}${appBasePath}/logo.svg` : `${appBasePath}/logo.svg`,
      },
      variables: {
        colorPrimary: "#7C9BFF",
        colorForeground: "#F4F6FA",
        colorMutedForeground: "#9DA7BC",
        colorDanger: "#F87171",
        colorBackground: "#10131B",
        colorInput: "#161B26",
        colorInputForeground: "#F4F6FA",
        colorNeutral: "#F4F6FA",
        fontFamily: '"Manrope", -apple-system, BlinkMacSystemFont, sans-serif',
        borderRadius: "12px",
      },
      elements: {
        rootBox: { width: "100%", display: "flex", justifyContent: "center" },
        cardBox: {
          backgroundColor: "#10131B",
          border: "1px solid rgba(255, 255, 255, 0.1)",
          borderRadius: "18px",
          width: "440px",
          maxWidth: "100%",
          boxShadow: "0 24px 64px rgba(0, 0, 0, 0.55)",
        },
        card: { backgroundColor: "transparent", boxShadow: "none", border: "none" },
        footer: { backgroundColor: "transparent", boxShadow: "none", border: "none" },
        headerTitle: { color: "#F4F6FA", fontWeight: 700 },
        headerSubtitle: { color: "#9DA7BC" },
        formFieldLabel: { color: "#D6DCE8" },
        formFieldInput: {
          backgroundColor: "#161B26",
          borderColor: "rgba(255, 255, 255, 0.14)",
          color: "#F4F6FA",
        },
        formButtonPrimary: {
          backgroundColor: "#7C9BFF",
          color: "#0A0D14",
          fontWeight: 600,
        },
        socialButtonsBlockButton: {
          backgroundColor: "#161B26",
          borderColor: "rgba(255, 255, 255, 0.14)",
        },
        socialButtonsBlockButtonText: { color: "#F4F6FA" },
        footerActionText: { color: "#9DA7BC" },
        footerActionLink: { color: "#9DB5FF" },
        dividerText: { color: "#8B95AA" },
        dividerLine: { backgroundColor: "rgba(255, 255, 255, 0.1)" },
        alertText: { color: "#FCA5A5" },
      },
    };
  }, []);

  if (!clerkPubKey) {
    return (
      <AppAuthContext.Provider value={defaultAuthContext}>
        {children}
      </AppAuthContext.Provider>
    );
  }

  return (
    <ClerkProvider
      publishableKey={clerkPubKey}
      proxyUrl={clerkProxyUrl}
      appearance={appearance}
      signInUrl={`${appBasePath}/sign-in`}
      signUpUrl={`${appBasePath}/sign-up`}
      routerPush={(to) => navigate(stripBase(to))}
      routerReplace={(to) => navigate(stripBase(to), { replace: true })}
      localization={{
        signIn: {
          start: {
            title: "Sign in to AdCraft",
            subtitle: "Access your projects and shared workspaces",
          },
        },
        signUp: {
          start: {
            title: "Create your AdCraft account",
            subtitle: "Start creating and collaborating with OBAC access control",
          },
        },
      }}
    >
      <ClerkAuthBridge>{children}</ClerkAuthBridge>
    </ClerkProvider>
  );
}
