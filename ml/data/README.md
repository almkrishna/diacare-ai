# Dataset

`pima_diabetes.csv` is the **Pima Indians Diabetes Database**: 768 women aged 21 or older of Pima Indian
heritage, 8 measurements and a diabetes outcome (268 positive). It is bundled so that training needs no download.

- Origin: National Institute of Diabetes and Digestive and Kidney Diseases.
  Smith J.W., Everhart J.E., Dickson W.C., Knowler W.C., Johannes R.S. (1988). *Using the ADAP learning algorithm
  to forecast the onset of diabetes mellitus.* Proc. Annual Symposium on Computer Application in Medical Care, 261–265.
- Distributed through the UCI Machine Learning Repository and Kaggle (listed there as CC0 / public domain).
- This copy was fetched on 2026-12-22 from two independent public mirrors and the two were confirmed identical.

Columns: `Pregnancies, Glucose, BloodPressure, SkinThickness, Insulin, BMI, DiabetesPedigreeFunction, Age, Outcome`.

A zero in `Glucose`, `BloodPressure`, `SkinThickness`, `Insulin` or `BMI` means the value was not recorded.
`ml/train.py` treats those zeros as missing.
