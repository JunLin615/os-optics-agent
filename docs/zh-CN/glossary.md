# 光学术语表

[OS Optics Agent](../../README.md) · [English](../en/glossary.md) · 简体中文

设计需求、结果和本文档中使用的术语，以及智能体和文档采用的中文译名。

## 光束与光源

| English | 中文 | 含义 |
| --- | --- | --- |
| Gaussian beam | 高斯光束 | 横截面光强分布为高斯函数（TEM00）的激光束 |
| 1/e² radius | 1/e² 半径 | 光强降到峰值 1/e²（13.5%）处的半径；最常用的光束尺寸度量 |
| waist | 束腰 | 高斯光束最细的位置；该处半径即束腰半径 |
| M² (beam quality factor) | M²（光束质量因子） | 光束偏离理想高斯光束的程度；理想 TEM00 光束为 1 |
| divergence half-angle | 发散半角 | 远场中光束 1/e² 半径增长的半角 |
| Rayleigh range | 瑞利长度 | 从束腰起光斑面积增大一倍的距离 |
| collimate | 准直 | 把发散光束变为近似平行光束 |
| wavelength | 波长 | 以 nm 或 µm 表示；F、d、C 谱线分别为 486.1、587.6、656.3 nm |

## 系统

| English | 中文 | 含义 |
| --- | --- | --- |
| beam expander (Galilean, Keplerian) | 扩束器（伽利略式、开普勒式） | 放大光束的两组透镜；伽利略式没有内部焦点，开普勒式有 |
| spatial filter, pinhole | 空间滤波器、针孔 | 在内部焦点处放置针孔、用于滤除光束噪声的开普勒望远系统 |
| achromatic doublet | 消色差双合透镜 | 由两种不同玻璃组成、使两个或更多波长会聚于同一焦点的透镜组 |
| objective | 物镜 | 成像的透镜组 |
| asphere | 非球面 | 面形偏离球面以减小像差的表面 |
| fiber collimator | 光纤准直器 | 把光纤输出变为准直光束的透镜 |

## 成像

| English | 中文 | 含义 |
| --- | --- | --- |
| effective focal length (EFL) | 有效焦距 | 整个系统的焦距 |
| f-number | F 数 | 焦距除以入瞳直径 |
| field angle, field | 视场角、视场 | 物点相对光轴的角度 |
| image plane | 像面 | 成像并进行评估的平面 |
| entrance pupil, stop | 入瞳、孔径光阑 | 限制到达像面光线的孔径 |
| chief ray, marginal ray | 主光线、边缘光线 | 通过光阑中心的光线；通过光阑边缘的光线 |
| RMS spot radius | 均方根弥散斑半径 | 像面上光线落点的均方根半径 |
| aberration | 像差 | 偏离理想成像（球差、彗差、像散、场曲、畸变、色差） |
| PSF, MTF | 点扩散函数、调制传递函数 | 点的像；对比度传递随空间频率的变化 |
| diffraction limit | 衍射极限 | 波长和孔径所允许的最小光斑 |
| paraxial | 近轴 | 光轴附近的小角度近似 |

## 透镜与材料

| English | 中文 | 含义 |
| --- | --- | --- |
| prescription | 光学处方（结构参数） | 定义透镜系统的曲率半径、厚度、玻璃和孔径 |
| surface vertex | 面顶点 | 表面与光轴的交点 |
| clear radius, clear aperture | 通光半径、通光孔径 | 透镜表面可用的半径（直径） |
| working distance | 工作距离 | 从最后一个透镜表面到焦点或工作面的距离 |
| catalog glass (N-BK7, N-SF11...) | 目录玻璃 | 厂商目录中的玻璃，附有公开的色散数据 |
| Sellmeier equation | Sellmeier 色散公式 | 给出玻璃折射率随波长变化的公式 |
| catalog part | 目录元件 | 从供应商购买的现货透镜 |

## 设计过程

| English | 中文 | 含义 |
| --- | --- | --- |
| brief, requirement | 设计需求、指标 | 你提出的要求；每条编号指标都会被检查 |
| Project | 工程（Project） | 可编辑的 OS Optics 设计文件（`project.json`） |
| target | 目标 | 在工程中声明的指标，每次计算都会评估 |
| run | 运行（计算结果） | 引擎对工程的一次计算，保存在 `results/` 下 |
| ray tracing | 光线追迹 | 追踪光线通过各个表面 |
| merit function | 评价函数 | 优化器要最小化的数值 |
| optimization, sweep | 优化、参数扫描 | 自动改进变量；在一系列取值上计算 |
| sensitivity, tolerance, yield | 灵敏度、公差、良率 | 结果随误差的变化量；允许的误差；合格产品所占比例 |
| Monte Carlo | 蒙特卡洛 | 对误差随机抽样以估计良率 |
| design tree, node, branch | 设计树、节点、分支 | 已保存的设计状态历史以及探索过的备选方案 |
| assessment: MET, INDETERMINATE, OUT_OF_MODEL | 评估：满足（MET）、无法判定（INDETERMINATE）、超出模型（OUT_OF_MODEL） | 只有 `MET` 算通过 |
| outcome: DELIVERED, INFEASIBLE, BLOCKED | 结果：已交付、不可行、受阻 | 见 [快速入门](quick-start.md#6-查看结果) |
| assumption | 假设 | 需求未规定时智能体做出的选择 |
