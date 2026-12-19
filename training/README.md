# YuNet training and evaluation

Source: [ShiqiYu/libfacedetection.train](https://github.com/ShiqiYu/libfacedetection.train), cloned at commit `dca340aa082c71081a68d17db8e58b33a58a914b` into `libfacedetection.train/`.

This repository trains the **YuNet face detector**. It does not train the SFace identity recognizer used to identify employees in Smart Attendance. The production models in `backend/models/` are left unchanged until a trained detector is evaluated for compatibility and quality.

## Data and outputs

WIDER FACE train and validation images go in `libfacedetection.train/data/widerface/WIDER_train/images` and `WIDER_val/images`. The clone already includes SCRFD `labelv2` annotations. The training and validation archives were downloaded from the [CUHK-CSE WIDER FACE dataset](https://huggingface.co/datasets/CUHK-CSE/wider_face/tree/main/data), and their SHA-256 values matched the published values. There are 12,880 training image files (12,876 labeled records) and 3,226 validation images.

Training artifacts and saved charts go in `results/`. The folders `libfacedetection.train/`, `.venv/`, and `results/` are ignored by Git because they contain downloaded software, data, and large generated files. The limited 640 px experiment, [Vietnamese result report](results/yunet_n_640/REPORT.md), and [detailed Word analysis](results/yunet_n_640/PHAN_TICH_BIEU_DO_YUNET_CHI_TIET.docx) are in `results/yunet_n_640/`. An earlier 320 px trial is retained in `results/yunet_n/` for transparency; it had worse detection results.

## Full training from scratch (prepared, not started)

[yunet_n_from_scratch_640.json](yunet_n_from_scratch_640.json) records the complete parameter set. It matches the upstream README's YuNet_n example: 640 epochs, 640 px input, batch 16, 2 workers, CUDA, checkpoint every 80 epochs, and validation every 100 epochs. The optimizer and learning-rate schedule are the defaults in the pinned upstream CLI: SGD, learning rate 0.01, momentum 0.9, weight decay 0.0005, 1,500 warmup iterations, and learning-rate drops at epochs 400 and 544. All WIDER FACE records are used. No released checkpoint is loaded, so model weights start randomly. The upstream CLI does not read JSON directly; the file is a portable parameter record.

Run this on the training computer, after installing a CUDA-enabled PyTorch build and placing the complete WIDER FACE dataset under the cloned repository:

```powershell
$source = (Resolve-Path .\training\libfacedetection.train).Path
$python = (Resolve-Path .\training\.venv\Scripts\python.exe).Path
subst Y: $source
Set-Location Y:\
& $python -m yunet_train.cli.train --variant yunet_n --epochs 640 --batch-size 16 --workers 2 --device cuda --image-size 640 --min-face-size 10 --lr 0.01 --lr-steps 400 544 --lr-gamma 0.1 --warmup-iters 1500 --warmup-ratio 0.001 --momentum 0.9 --weight-decay 0.0005 --checkpoint-interval 80 --eval-interval 100 --img-prefix 'Y:\data\widerface\WIDER_train\images' --val-img-prefix 'Y:\data\widerface\WIDER_val\images' --work-dir work_dirs/yunet_n_from_scratch_640
```

The `Y:` mapping avoids Windows path-length errors when OpenCV reads WIDER FACE filenames. Batch 16 is the upstream reference setting, not a measured optimum for every GPU. Test one small batch on the actual training GPU before launching 640 epochs; if it runs out of memory, lower batch size and tune learning rate there. Checkpoints in `work_dirs/yunet_n_from_scratch_640/` are separate from the earlier fine-tuning experiment. This training has not been run on the current computer.

## Metrics

The upstream training loop records `loss`, classification, bounding box, objectness and landmark losses, learning rate, elapsed time, and validation loss in CSV and TensorBoard. `evaluate_run.py` additionally produces precision, recall, F1 and AP50 on a labeled validation subset, with IoU threshold 0.5. Its primary F1 score uses confidence threshold 0.5; it also reports the best threshold on the **same** subset as a diagnostic, not an unbiased final result. A conventional classification accuracy is undefined for face detection because the background has no finite count of negative boxes.

The PNG charts are `loss.png`, `loss_components.png`, `learning_rate.png`, `precision_recall.png`, `f1_by_threshold.png`, `comparison_full.png`, and `wider_ap_comparison.png`. Numeric outputs are `metrics.csv`, `val_metrics.csv`, `detection_metrics.csv`, and `summary.json`.

## Reproduce

From the project root in PowerShell, after downloading the dataset and installing dependencies in `training/.venv`:

```powershell
$project = (Resolve-Path .).Path
$source = Join-Path $project 'training\libfacedetection.train'
$python = Join-Path $project 'training\.venv\Scripts\python.exe'
$result = Join-Path $project 'training\results\yunet_n_640'
subst Y: $source
Set-Location Y:\
& $python -m yunet_train.tools.check_widerface --split train --check-images 10
& $python -m yunet_train.tools.check_widerface --split val --check-images 10
& $python -m yunet_train.cli.train --variant yunet_n --init-weights weights/yunet_n.pth --epochs 3 --batch-size 2 --workers 0 --device cpu --image-size 640 --limit-samples 300 --eval-interval 1 --eval-limit-samples 200 --sample-seed 42 --warmup-iters 0 --lr 0.00001 --img-prefix 'Y:\data\widerface\WIDER_train\images' --val-img-prefix 'Y:\data\widerface\WIDER_val\images' --work-dir $result
& $python (Join-Path $project 'training\evaluate_run.py') (Join-Path $result 'best_loss.pth') --variant yunet_n --limit-samples 3226 --sample-seed 43 --image-size 640 --device cpu --img-prefix 'Y:\data\widerface\WIDER_val\images' --wider-ap --work-dir $result --output-dir (Join-Path $result 'evaluation_full')
```

`Y:` shortens the dataset path because some WIDER FACE filenames exceed the Windows 260-character path limit when read through OpenCV. The evaluation samples are seeded and the full 3,226-image validation run uses all records.

`--init-weights` and `--sample-seed` are small local additions to the cloned upstream train CLI. `yunet_cli.patch` records the changes; after cloning the same upstream commit again, apply it with `git apply ..\yunet_cli.patch`. Initialization loads released YuNet weights but starts a new optimizer and epoch count. For full quality training, use all WIDER FACE images, the upstream 640-epoch schedule, and sufficient GPU resources, then evaluate on the full validation set. The short run above is a limited experiment and should not be presented as a production model.

WIDER FACE's [dataset license](https://huggingface.co/datasets/CUHK-CSE/wider_face) is CC BY-NC-ND 4.0. Check usage rights before using a model trained on this data in a commercial deliverable.
