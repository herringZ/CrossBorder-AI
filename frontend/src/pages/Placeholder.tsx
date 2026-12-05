import { Button, Empty, Typography } from 'antd';

interface PlaceholderProps {
  title: string;
  description: string;
}

/** 阶段 0 占位页：用于展示信息架构中尚未开发的菜单项。 */
export default function Placeholder({ title, description }: PlaceholderProps) {
  return (
    <div>
      <div className="page-header">
        <h2>{title}</h2>
        <div className="sub">{description}</div>
      </div>
      <Empty
        description={
          <Typography.Text type="secondary">
            阶段 0 仅交付原型骨架，本页面为信息架构占位，待后续阶段实现。
          </Typography.Text>
        }
      >
        <Button type="primary" disabled>
          敬请期待
        </Button>
      </Empty>
    </div>
  );
}
