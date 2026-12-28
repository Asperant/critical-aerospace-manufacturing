"""Non-Ultralytics Vision networks for the WP-VDATA-005 campaign (CHG-105).

All networks take a normalised ``[N, 3, H, W]`` float tensor and return
probabilities, so the exported ONNX is self-contained:

- classifiers return ``[N, 1]`` defect probability;
- ``UNetR18`` returns a ``[N, 1, H, W]`` defect probability map.

Ladder roles (01 Vision baseline ladder):
- ``SmallCNN``: VIS-CLS-B2, a small CNN trained from scratch.
- ``ResNet18Classifier``: VIS-CLS-B3, torchvision ResNet18 with ImageNet init.
- ``UNetR18``: VIS-SEG-B1, a U-Net with a ResNet18 encoder (project implementation).
- ``CustomDefectNet``: project-original proposed candidate (see its docstring).
"""

from __future__ import annotations

import torch
import torchvision
from torch import nn
from torch.nn import functional as F

MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


class _Prob(nn.Module):
    """``logits`` for training losses; ``forward`` (and the ONNX export) gives probabilities."""

    def logits(self, x: torch.Tensor) -> torch.Tensor:
        raise NotImplementedError

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return torch.sigmoid(self.logits(x))


def _bn_act(
    cin: int, cout: int, kernel: tuple[int, int] = (3, 3), stride: int = 1
) -> nn.Sequential:
    pad = (kernel[0] // 2, kernel[1] // 2)
    return nn.Sequential(
        nn.Conv2d(cin, cout, kernel, stride, pad, bias=False),
        nn.BatchNorm2d(cout),
        nn.ReLU(inplace=True),
    )


class SmallCNN(_Prob):
    """Four conv blocks + global average pooling; trained from scratch."""

    def __init__(self, width: int = 32) -> None:
        super().__init__()
        chans = [3, width, width * 2, width * 4, width * 8]
        self.features = nn.Sequential(
            *(
                nn.Sequential(_bn_act(chans[i], chans[i + 1]), nn.MaxPool2d(2))
                for i in range(4)
            )
        )
        self.head = nn.Linear(chans[-1], 1)

    def logits(self, x: torch.Tensor) -> torch.Tensor:
        return self.head(self.features(x).mean((2, 3)))


class ResNet18Classifier(_Prob):
    def __init__(self, pretrained: bool = True) -> None:
        super().__init__()
        weights = (
            torchvision.models.ResNet18_Weights.IMAGENET1K_V1 if pretrained else None
        )
        net = torchvision.models.resnet18(weights=weights)
        net.fc = nn.Linear(net.fc.in_features, 1)
        self.net = net

    def logits(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class _Strip(nn.Module):
    """Residual block whose two branches see a square and a vertically elongated field.

    KolektorSDD2 images are tall commutator strips; defects are small and often
    elongated along the strip. The anisotropic (7x3) branch widens the receptive
    field along the strip without the cost of a 7x7 kernel.
    """

    def __init__(self, cin: int, cout: int, stride: int) -> None:
        super().__init__()
        half = cout // 2
        self.square = _bn_act(cin, half, (3, 3), stride)
        self.tall = _bn_act(cin, cout - half, (7, 3), stride)
        self.mix = nn.Sequential(
            nn.Conv2d(cout, cout, 1, bias=False), nn.BatchNorm2d(cout)
        )
        self.skip = (
            nn.Identity()
            if cin == cout and stride == 1
            else nn.Sequential(
                nn.Conv2d(cin, cout, 1, stride, bias=False), nn.BatchNorm2d(cout)
            )
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        y = self.mix(torch.cat([self.square(x), self.tall(x)], 1))
        return F.relu(y + self.skip(x))


class ClassicalFeatures(nn.Module):
    """Fixed (not learned) image-processing features, inside the graph.

    Sobel gradient magnitude and local deviation (|x - 15x15 box mean|) on the
    grey image, each summarised by mean, std, max and the mean of the top 1 % of
    values; the row profile of the local deviation adds its max and std along the
    strip. 10 values per image; exported to ONNX with the network.
    """

    def __init__(self) -> None:
        super().__init__()
        sobel = torch.tensor([[-1.0, 0.0, 1.0], [-2.0, 0.0, 2.0], [-1.0, 0.0, 1.0]])
        self.register_buffer("kernels", torch.stack([sobel, sobel.T]).unsqueeze(1))

    @staticmethod
    def _stats(m: torch.Tensor) -> torch.Tensor:
        flat = m.flatten(1)
        k = max(1, flat.shape[1] // 100)
        top = torch.topk(flat, k, dim=1).values.mean(1)
        return torch.stack([flat.mean(1), flat.std(1), flat.amax(1), top], 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        grey = x.mean(1, keepdim=True)
        g = F.conv2d(grey, self.kernels, padding=1)
        grad = torch.sqrt(g.pow(2).sum(1, keepdim=True) + 1e-6)
        dev = (grey - F.avg_pool2d(grey, 15, 1, 7, count_include_pad=False)).abs()
        rows = dev.mean(3).flatten(1)
        profile = torch.stack([rows.amax(1), rows.std(1)], 1)
        return torch.cat([self._stats(grad), self._stats(dev), profile], 1)


class CustomDefectNet(_Prob):
    """Project-original classifier for small defects on strip-shaped parts.

    - strip-aware residual stages (square + 7x3 branches);
    - global average *and* max pooling, so one small defect is not averaged away;
    - optional fusion of fixed classical features (``ClassicalFeatures``) with the
      learned embedding. ``classical=False`` is the ablation without them.
    """

    def __init__(self, classical: bool = True, width: int = 32) -> None:
        super().__init__()
        w = width
        self.stem = _bn_act(3, w, (3, 3), 2)
        self.stages = nn.Sequential(
            _Strip(w, w, 1),
            _Strip(w, 2 * w, 2),
            _Strip(2 * w, 4 * w, 2),
            _Strip(4 * w, 8 * w, 2),
            _Strip(8 * w, 8 * w, 1),
        )
        self.classical = ClassicalFeatures() if classical else None
        extra = 10 if classical else 0
        self.norm = nn.BatchNorm1d(extra) if classical else None
        self.head = nn.Sequential(
            nn.Linear(16 * w + extra, 64), nn.ReLU(inplace=True), nn.Linear(64, 1)
        )

    def logits(self, x: torch.Tensor) -> torch.Tensor:
        f = self.stages(self.stem(x))
        emb = torch.cat([f.mean((2, 3)), f.amax((2, 3))], 1)
        if self.classical is not None and self.norm is not None:
            emb = torch.cat([emb, self.norm(self.classical(x))], 1)
        return self.head(emb)


class _Up(nn.Module):
    def __init__(self, cin: int, cskip: int, cout: int) -> None:
        super().__init__()
        self.conv = nn.Sequential(_bn_act(cin + cskip, cout), _bn_act(cout, cout))

    def forward(self, x: torch.Tensor, skip: torch.Tensor) -> torch.Tensor:
        x = F.interpolate(x, size=skip.shape[2:], mode="bilinear", align_corners=False)
        return self.conv(torch.cat([x, skip], 1))


class UNetR18(_Prob):
    """U-Net with a torchvision ResNet18 (ImageNet) encoder."""

    def __init__(self, pretrained: bool = True) -> None:
        super().__init__()
        weights = (
            torchvision.models.ResNet18_Weights.IMAGENET1K_V1 if pretrained else None
        )
        r = torchvision.models.resnet18(weights=weights)
        self.enc0 = nn.Sequential(r.conv1, r.bn1, r.relu)  # /2, 64
        self.pool = r.maxpool
        self.enc1, self.enc2, self.enc3, self.enc4 = (
            r.layer1,
            r.layer2,
            r.layer3,
            r.layer4,
        )
        self.up3 = _Up(512, 256, 256)
        self.up2 = _Up(256, 128, 128)
        self.up1 = _Up(128, 64, 64)
        self.up0 = _Up(64, 64, 32)
        self.out = nn.Conv2d(32, 1, 1)

    def logits(self, x: torch.Tensor) -> torch.Tensor:
        e0 = self.enc0(x)
        e1 = self.enc1(self.pool(e0))
        e2 = self.enc2(e1)
        e3 = self.enc3(e2)
        e4 = self.enc4(e3)
        d = self.up0(self.up1(self.up2(self.up3(e4, e3), e2), e1), e0)
        return F.interpolate(
            self.out(d), size=x.shape[2:], mode="bilinear", align_corners=False
        )


MODELS = {
    "smallcnn": lambda: SmallCNN(),
    "resnet18": lambda: ResNet18Classifier(),
    "cdn": lambda: CustomDefectNet(classical=True),
    "cdn-noclassic": lambda: CustomDefectNet(classical=False),
    "unet-r18": lambda: UNetR18(),
}
SEGMENTATION = {"unet-r18"}
