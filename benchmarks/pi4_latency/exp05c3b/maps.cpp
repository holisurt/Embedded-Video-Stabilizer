// EXP05C2A: isolated rectification parity, no change to the B2B runtime.
#include <opencv2/core.hpp>
#include <opencv2/calib3d.hpp>
#include <opencv2/imgproc.hpp>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iomanip>
#include <stdexcept>
#include <vector>
#include <string>
#include <cmath>

constexpr int width=1280,height=720;
const cv::Size size(width,height);
struct Profile {cv::Matx33d intrinsics; cv::Vec<double,5> distortion;};
struct Rectifier {
    cv::Mat map1_,map2_,invalid_,support_; int safe_border_=0;
    explicit Rectifier(const Profile&);
    cv::Mat apply(const cv::Mat&) const;
};
// Extracted verbatim from verified B2B source by prepare.py.
#include "original_rectifier.inc"
static void need(bool ok,const char* why){if(!ok)throw std::runtime_error(why);}
int main(int argc,char**argv){try{
    need(argc==3,"usage: maps ORIGINAL_KD_TXT OUT_DIR");
    Profile p{};std::ifstream cal(argv[1]);
    for(double& v:p.intrinsics.val)need(bool(cal>>v)&&std::isfinite(v),"K read");
    for(double& v:p.distortion.val)need(bool(cal>>v)&&std::isfinite(v),"D read");
    const double scale=4.0/3.0;
    const cv::Matx33d resize{scale,0,(scale-1)*0.5,0,scale,(scale-1)*0.5,0,0,1};
    p.intrinsics=resize*p.intrinsics;
    cv::setNumThreads(2);Rectifier r(p);
    need(r.map1_.type()==CV_16SC2&&r.map2_.type()==CV_16UC1&&r.invalid_.type()==CV_8UC1,"map types");
    for(const auto& item:std::vector<std::pair<std::string,cv::Mat>>{{"map1.bin",r.map1_},{"map2.bin",r.map2_},{"invalid.bin",r.invalid_}}){
        need(item.second.isContinuous(),"map continuity");std::ofstream f(std::string(argv[2])+"/"+item.first,std::ios::binary);
        f.write(reinterpret_cast<const char*>(item.second.data),item.second.total()*item.second.elemSize());need(bool(f),"map write");
    }
    std::cout<<"OpenCV="<<CV_VERSION<<" synthetic resize maps; invalid="<<cv::countNonZero(r.invalid_)<<std::endl;
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<std::endl;return 1;}}
