# Optics glossary

[OS Optics Agent](../../README.md) · English · [简体中文](../zh-CN/glossary.md)

Terms used in briefs, outcomes and these documents, with the Chinese term the agent and the documents use.

## Beams and sources

| English | 中文 | Meaning |
| --- | --- | --- |
| Gaussian beam | 高斯光束 | a laser beam whose intensity profile across the axis is a Gaussian (TEM00) |
| 1/e² radius | 1/e² 半径 | the radius at which the intensity falls to 1/e² (13.5 %) of its peak; the usual measure of beam size |
| waist | 束腰 | the place where a Gaussian beam is narrowest; its radius is the waist radius |
| M² (beam quality factor) | M²（光束质量因子） | how far a beam is from an ideal Gaussian; 1 for an ideal TEM00 beam |
| divergence half-angle | 发散半角 | the far-field half-angle at which the beam's 1/e² radius grows |
| Rayleigh range | 瑞利长度 | the distance from the waist over which the beam area doubles |
| collimate | 准直 | turn a diverging beam into a nearly parallel one |
| wavelength | 波长 | given in nm or µm; F, d and C lines are 486.1, 587.6 and 656.3 nm |

## Systems

| English | 中文 | Meaning |
| --- | --- | --- |
| beam expander (Galilean, Keplerian) | 扩束器（伽利略式、开普勒式） | a pair of lens groups that enlarges a beam; Galilean has no internal focus, Keplerian has one |
| spatial filter, pinhole | 空间滤波器、针孔 | a Keplerian telescope with a pinhole at its internal focus that removes beam noise |
| achromatic doublet | 消色差双合透镜 | two lenses of different glasses that bring two or more wavelengths to one focus |
| objective | 物镜 | the lens group that forms the image |
| asphere | 非球面 | a surface whose shape departs from a sphere, to reduce aberrations |
| fiber collimator | 光纤准直器 | a lens that turns the output of an optical fiber into a collimated beam |

## Imaging

| English | 中文 | Meaning |
| --- | --- | --- |
| effective focal length (EFL) | 有效焦距 | the focal length of the whole system |
| f-number | F 数 | focal length divided by entrance pupil diameter |
| field angle, field | 视场角、视场 | the angle of an object point from the axis |
| image plane | 像面 | the plane where the image is formed and assessed |
| entrance pupil, stop | 入瞳、孔径光阑 | the aperture that limits the light reaching the image |
| chief ray, marginal ray | 主光线、边缘光线 | the ray through the centre of the stop; the ray through its edge |
| RMS spot radius | 均方根弥散斑半径 | the root-mean-square radius of the ray hits on the image plane |
| aberration | 像差 | departure from perfect imaging (spherical, coma, astigmatism, field curvature, distortion, chromatic) |
| PSF, MTF | 点扩散函数、调制传递函数 | the image of a point; contrast transfer versus spatial frequency |
| diffraction limit | 衍射极限 | the smallest spot that the wavelength and aperture allow |
| paraxial | 近轴 | the small-angle approximation near the axis |

## Lenses and materials

| English | 中文 | Meaning |
| --- | --- | --- |
| prescription | 光学处方（结构参数） | the radii, thicknesses, glasses and apertures that define a lens system |
| surface vertex | 面顶点 | where a surface crosses the optical axis |
| clear radius, clear aperture | 通光半径、通光孔径 | the usable radius (diameter) of a lens surface |
| working distance | 工作距离 | from the last lens surface to the focus or work plane |
| catalog glass (N-BK7, N-SF11...) | 目录玻璃 | a glass from a maker's catalog, with published dispersion data |
| Sellmeier equation | Sellmeier 色散公式 | the formula giving a glass's refractive index versus wavelength |
| catalog part | 目录元件 | a stock lens bought from a vendor |

## Design process

| English | 中文 | Meaning |
| --- | --- | --- |
| brief, requirement | 设计需求、指标 | what you ask for; each numbered requirement is checked |
| Project | 工程（Project） | the editable OS Optics design file (`project.json`) |
| target | 目标 | a requirement declared in the Project, assessed on every run |
| run | 运行（计算结果） | one evaluation of a Project by the engine, saved under `results/` |
| ray tracing | 光线追迹 | following rays through the surfaces |
| merit function | 评价函数 | the number an optimizer minimizes |
| optimization, sweep | 优化、参数扫描 | automatic improvement of variables; evaluating a range of values |
| sensitivity, tolerance, yield | 灵敏度、公差、良率 | how much a result changes per error; allowed errors; share of builds that pass |
| Monte Carlo | 蒙特卡洛 | random sampling of errors to estimate yield |
| design tree, node, branch | 设计树、节点、分支 | the saved history of design states and the alternatives explored |
| assessment: MET, INDETERMINATE, OUT_OF_MODEL | 评估：满足（MET）、无法判定（INDETERMINATE）、超出模型（OUT_OF_MODEL） | only `MET` is a pass |
| outcome: DELIVERED, INFEASIBLE, BLOCKED | 结果：已交付、不可行、受阻 | see [Quick Start](quick-start.md#6-review-the-result) |
| assumption | 假设 | a choice the agent made where the brief left it open |
