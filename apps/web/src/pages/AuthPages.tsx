import { SignIn, SignUp } from "@clerk/react";
import { Link } from "react-router-dom";
import { appBasePath, isClerkEnabled } from "../auth/ClerkAuthProvider";
import { useLocale } from "../i18n/locale.tsx";
import "../features/obac/obac.css";

export function SignInPage() {
  const { locale } = useLocale();
  const zh = locale === "zh-CN";

  return (
    <div className="auth-page-shell">
      <div className="auth-page-header">
        <Link className="auth-back-link" to="/">
          ← {zh ? "返回首页" : "Back to home"}
        </Link>
      </div>
      <div className="auth-page-card-wrap">
        {isClerkEnabled() ? (
          <SignIn
            routing="path"
            path={`${appBasePath}/sign-in`}
            signUpUrl={`${appBasePath}/sign-up`}
            fallbackRedirectUrl={`${appBasePath}/projects`}
          />
        ) : (
          <div className="auth-unavailable-card">
            <h2>{zh ? "登录未配置" : "Authentication unavailable"}</h2>
            <p>{zh ? "当前环境未配置 Clerk 认证密钥。" : "Clerk authentication keys are not configured in this environment."}</p>
          </div>
        )}
      </div>
    </div>
  );
}

export function SignUpPage() {
  const { locale } = useLocale();
  const zh = locale === "zh-CN";

  return (
    <div className="auth-page-shell">
      <div className="auth-page-header">
        <Link className="auth-back-link" to="/">
          ← {zh ? "返回首页" : "Back to home"}
        </Link>
      </div>
      <div className="auth-page-card-wrap">
        {isClerkEnabled() ? (
          <SignUp
            routing="path"
            path={`${appBasePath}/sign-up`}
            signInUrl={`${appBasePath}/sign-in`}
            fallbackRedirectUrl={`${appBasePath}/projects`}
          />
        ) : (
          <div className="auth-unavailable-card">
            <h2>{zh ? "注册未配置" : "Sign up unavailable"}</h2>
            <p>{zh ? "当前环境未配置 Clerk 认证密钥。" : "Clerk authentication keys are not configured in this environment."}</p>
          </div>
        )}
      </div>
    </div>
  );
}
