// M1 编辑器移动引导页（轨道文本 §三：本文件属主 = M1）
// 路由消费方：FormEditorPage 手机视口分支（/forms/:id/edit）。
// 依据架构文档 §6.3 范围切分：画布「编辑不适配、阅览开放」——
// 表单设计器的拖拽画布在手机上无意义，引导用户回桌面编辑；
// 桌面访问不受影响（该页只在 <768px 视口被渲染）。
import { useNavigate } from 'react-router-dom'

export default function EditorGuidePage() {
  const navigate = useNavigate()

  return (
    <div className="flex h-full items-center justify-center overflow-y-auto bg-[var(--bg0)] px-5 py-10">
      <div className="w-full max-w-[360px] rounded-[14px] border border-[var(--border)] bg-[var(--bg1)] p-6 shadow-[var(--shadow-md)]">
        {/* 图标：电脑示意 */}
        <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-[var(--accent-soft)]">
          <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="text-[var(--text-info)]" aria-hidden>
            <rect x="2" y="4" width="20" height="12" rx="2" />
            <path d="M8 20h8M12 16v4" />
          </svg>
        </div>

        <h1 className="text-center text-[16px] font-semibold text-[var(--text)]">编辑请在电脑上进行</h1>
        <p className="mt-2 text-center text-[13px] leading-relaxed text-[var(--text-3)]">
          表单设计器的拖拽画布暂不支持在手机上操作。
          请在电脑上编辑表单；手机上可以
          <span className="text-[var(--text)]">查看收集列表与填写表单</span>。
        </p>

        <div className="mt-6 flex flex-col gap-2">
          <button onClick={() => navigate(-1)} className="btn btn-primary w-full py-2.5 text-[14px]">
            返回上一页
          </button>
          <button onClick={() => navigate('/forms')} className="btn w-full py-2.5 text-[14px]">
            查看收集列表
          </button>
        </div>
      </div>
    </div>
  )
}
