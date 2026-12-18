import os
import glob
import torch
import gradio as gr
from PIL import Image
from torchvision import transforms
from architecture import ResNetLungCancer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")

# المجلدات السبعة التي دُرّب عليها النموذج (بترتيب ImageFolder الأبجدي = ترتيب مخرجات النموذج)
FALLBACK_FOLDERS = [
    'adenocarcinoma',
    'adenocarcinoma_left.lower.lobe_T2_N0_M0_Ib',
    'large.cell.carcinoma',
    'large.cell.carcinoma_left.hilum_T2_N2_M0_IIIa',
    'normal',
    'squamous.cell.carcinoma',
    'squamous.cell.carcinoma_left.hilum_T1_N2_M0_IIIa',
]
CONF_THRESHOLD = 0.50   # تحت هذه النسبة يظهر تنبيه "ثقة منخفضة"


def find_model_path():
    candidates = [
        os.path.join(BASE_DIR, 'Model', 'lung_cancer_detection_model.pth'),
        os.path.join(BASE_DIR, 'lung_cancer_detection_model.pth'),
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    raise FileNotFoundError("لم يتم العثور على lung_cancer_detection_model.pth في:\n" + "\n".join(candidates))


def detect_arch(state_dict):
    """يستنتج نوع ResNet وعدد الفئات من الأوزان المحفوظة نفسها."""
    if 'resnet.layer1.0.conv3.weight' in state_dict:
        arch = 'resnet50'
    elif 'resnet.layer1.2.conv1.weight' in state_dict:
        arch = 'resnet34'
    else:
        arch = 'resnet18'
    num_classes = state_dict['fc.3.weight'].shape[0]
    return arch, num_classes


state_dict = torch.load(find_model_path(), map_location=device)
arch, num_classes = detect_arch(state_dict)
print(f"Detected architecture: {arch}, classes: {num_classes}")

model = ResNetLungCancer(num_classes=num_classes, arch=arch, use_pretrained=False)
model.load_state_dict(state_dict)
model = model.to(device)
model.eval()



def group_label(folder_name):
    # 'large.cell.carcinoma_left.hilum_T2_N2_M0_IIIa' -> 'Large Cell Carcinoma'
    return folder_name.split('_')[0].replace('.', ' ').replace('-', ' ').title()


def find_class_folders():
    for root in ('Processed_Data_Resplit', 'Data'):
        d = os.path.join(BASE_DIR, root, 'test')
        if os.path.isdir(d):
            folders = sorted(f for f in os.listdir(d) if os.path.isdir(os.path.join(d, f)))
            if folders:
                return folders
    return None


def build_groups(folders, n_out):
    """يدمج مجلدات الفئات في مجموعات رئيسية: كل ما قبل أول '_' في اسم المجلد."""
    if folders is None or len(folders) != n_out:
        folders = FALLBACK_FOLDERS if n_out == len(FALLBACK_FOLDERS) else None
    if folders is None:                      # لا نعرف الأسماء -> نعرض الفئات كما هي
        names = [f"Class {i}" for i in range(n_out)]
        return names, list(range(n_out)), None
    labels = [group_label(f) for f in folders]
    names = list(dict.fromkeys(labels))      # يحافظ على الترتيب ويحذف التكرار
    return names, [names.index(g) for g in labels], folders


class_names, class_to_group, class_folders = build_groups(find_class_folders(), num_classes)
class_to_group_t = torch.tensor(class_to_group, dtype=torch.long)
print(f"{num_classes} model outputs -> {len(class_names)} groups")
if class_folders:
    for i, f in enumerate(class_folders):
        print(f"  output {i}: {f}  ->  {class_names[class_to_group[i]]}")

preprocess = transforms.Compose([
    transforms.Resize(256),
    transforms.CenterCrop(224),
    transforms.ToTensor(),
    transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])
])


def predict(image):
    if image is None:
        return {}, ""
    image = image.convert('RGB')
    input_tensor = preprocess(image).unsqueeze(0).to(device)
    with torch.no_grad():
        probs = torch.softmax(model(input_tensor), dim=1)[0].cpu()
    # احتمال كل مجموعة = مجموع احتمالات المجلدات التابعة لها
    group_probs = torch.zeros(len(class_names)).index_add_(0, class_to_group_t, probs)
    result = {class_names[i]: float(group_probs[i]) for i in range(len(class_names))}
    top = float(group_probs.max())
    note = ""
    if top < CONF_THRESHOLD:
        note = (f"⚠️ Low confidence ({top:.0%}). The result is unreliable - "
                "the image may not be a typical chest CT slice.")
    return result, note


def find_examples(max_per_class=1):
    examples = []
    for root in ('Processed_Data_Resplit', 'Data'):
        test_dir = os.path.join(BASE_DIR, root, 'test')
        if not os.path.isdir(test_dir):
            continue
        for cls in sorted(os.listdir(test_dir)):
            files = sorted(glob.glob(os.path.join(test_dir, cls, '*.*')))[:max_per_class]
            examples.extend([[f] for f in files])
        if examples:
            break
    return examples or None


iface = gr.Interface(
    fn=predict,
    inputs=gr.Image(type="pil", label="CT Scan"),
    outputs=[
        gr.Label(num_top_classes=len(class_names), label="Diagnosis group"),
        gr.Markdown(),
    ],
    examples=find_examples(),
    description="Lung CT classification into 4 groups. Decision-support tool only - not a final diagnosis.",
)

if __name__ == "__main__":
    iface.launch()
