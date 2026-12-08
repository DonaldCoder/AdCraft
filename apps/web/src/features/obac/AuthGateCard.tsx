import { Link } from "react-router-dom";
import { useLocale } from "../../i18n/locale.tsx";
import "./obac.css";

export function AuthGateCard({
  title,
  description,
}: {
  title?: string;
  description?: string;
}) {
  const { locale } = useLocale();
  const zh = locale === "zh-CN";

  return (
    <section className="obac-auth-gate" aria-label={zh ? "需要登录" : "Sign in required"}>
      <div className="obac-auth-gate-card">
        <img className="obac-auth-gate-logo" src="/logo.svg" alt="AdCraft" width={48} height={48} />
        <h2>{title ?? (zh ? "登录以访问你的工作区" : "Sign in to access your workspace")}</h2>
        <p>
          {description ??
            (zh
              ? "已启用基于对象的访问控制（OBAC）。请先登录你的账号，以查看和管理你拥有或获授权的项目与资产。"
              : "Object-Based Access Control (OBAC) is enabled. Sign in to view and manage projects and assets shared with you.")}
        </p>
        <div className="obac-auth-gate-actions">
          <Link className="obac-primary-btn" to="/sign-in">
            {zh ? "立即登录" : "Sign in"}
          </Link>
          <Link className="obac-secondary-btn" to="/sign-up">
            {zh ? "创建账号" : "Create account"}
          </Link>
        </div>
      </div>
    </section>
  );
}
